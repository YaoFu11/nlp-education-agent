import argparse
import contextlib
import fcntl
import math
import sys
from collections import Counter
from pathlib import Path

from .client import BudgetReached, Ledger, LiveClient, ServiceError, provider_config
from .corpus import collect, split_units
from .export import export_dataset
from .mock import MockClient, fixture_units
from .pipeline import annotate, run_wave
from .planning import plan_wave
from .util import ROOT, allocate, atomic_text, digest, read_json, read_jsonl, write_json, write_jsonl


CONFIG = ROOT / "config" / "project.json"
MANIFEST = ROOT / "config" / "sources.json"


@contextlib.contextmanager
def exclusive(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another process is already using this run directory") from None
        yield


def count_type(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return result


def budget_type(value):
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite amount")
    return result


def summarize(root, metadata, config, ledger=None, pilot=False):
    units = read_jsonl(root / "knowledge_units.jsonl")
    records = [read_json(path) for path in sorted((root / "scenarios").glob("scene_*.json"))]
    pilot_targets = None
    output_dir = root / "dataset"
    if pilot or metadata["mode"] == "mock":
        output_dir = root / ("fixture_dataset" if metadata["mode"] == "mock" else "pilot_dataset")
        pilot_targets = {kind: {key: len(records) for key in config["split_weights"]} for kind in ("sft", "preference")}
    spend = ledger.stats(cumulative=False) if ledger else []
    stats = export_dataset(records, units, config, output_dir, metadata["mode"], spend, pilot_targets)
    stats["stage"] = "dry_run" if metadata["mode"] == "mock" else "pilot" if pilot else "production"
    stats["planned_scenarios"] = sum(len(read_json(path)) for path in root.glob("wave_*.json"))
    if pilot or metadata["mode"] == "mock":
        stats["targets_met"] = None
        stats["training_minimum_met"] = False
    stats["sft_only"] = config.get("sft_only", False)
    stats["models"] = metadata["models"]
    stats["usable_scenarios"] = sum(row["scenario"]["usable"] for row in records)
    stats["preference_scenarios_attempted"] = sum(row["plan"]["preference"] for row in records)
    stats["preference_status_by_operator"] = {
        operator: {
            "status": dict(Counter(row.get("preference_status", "not_recorded") for row in records
                                   if row["plan"].get("contrast_operator") == operator)),
            "contrast_failure_checks": dict(Counter(check for row in records if row["plan"].get("contrast_operator") == operator
                                                    for check in row.get("contrast_failure_checks", []))),
            "blind_failure_checks": dict(Counter(check for row in records if row["plan"].get("contrast_operator") == operator
                                                 for check in row.get("pair_failure_checks", [])))
        }
        for operator in config.get("operator_weights", {})
    }
    stats["generation_errors"] = dict(Counter(error["variant"] + ": " + error["reason"] for row in records for error in row["errors"]))
    stats["preference_pair_yield"] = stats["scenarios_with_pair"] / stats["preference_scenarios_attempted"] if stats["preference_scenarios_attempted"] else None
    sft_eligible = sum(split["sft"]["eligible"] for split in stats["splits"].values())
    stats["sft_eligible_yield"] = sft_eligible / len(records) if records else None
    if ledger:
        stats["total_estimated_cost"] = round(sum(row["estimated_spend"] for row in spend), 8)
        stats["cumulative_estimated_cost"] = round(sum(row["estimated_spend"] for row in ledger.stats()), 8)
        stats["cumulative_budget"] = ledger.budget
    if metadata.get("reused_knowledge"):
        stats["reused_knowledge"] = metadata["reused_knowledge"]
    write_json(output_dir / "summary.json", stats)
    return stats


def print_results(root, stats):
    for split, types in stats["splits"].items():
        print(f"{split}: {types['sft']['count']} SFT, {types['preference']['count']} preference", flush=True)
    print(f"Processed {stats['scenarios_processed']} scenarios, {stats['candidates_scored']} scored responses", flush=True)
    if "total_estimated_cost" in stats:
        print(f"Estimated usage for this run: {stats['total_estimated_cost']:.4f} {stats['models']['currency']}", flush=True)
        print(f"Estimated cumulative usage: {stats['cumulative_estimated_cost']:.4f} {stats['models']['currency']}", flush=True)
    directory = {"dry_run": "fixture_dataset", "pilot": "pilot_dataset", "production": "dataset"}[stats["stage"]]
    print(root / directory / "summary.json", flush=True)


def metadata_for(args, config, client, generators):
    out = {"mode": "mock" if args.command == "demo" else "live", "models": client.models(), "config_hash": digest(config),
           "pipeline_hash": digest([path.read_text(encoding="utf-8") for path in sorted((ROOT / "edu_synth").glob("*.py"))]),
           "prompts": {path.name: digest(path.read_text(encoding="utf-8")) for path in sorted((ROOT / "prompts").glob("*.txt"))}}
    if out["mode"] == "live":
        out["sources_file_hash"] = digest(read_json(args.sources))
        out["providers"] = generators
    return out


def prepare_units(args, root, config, metadata, client):
    path = root / "knowledge_units.jsonl"
    reused = metadata.get("reused_knowledge")
    if path.exists():
        units = read_jsonl(path)
        if reused and digest(units) != reused["hash"]:
            raise ValueError("Reused knowledge copy no longer matches the run metadata")
        return units
    if reused:
        units = read_jsonl(Path(reused["file"]))
        if digest(units) != reused["hash"]:
            raise ValueError("Origin knowledge changed before reuse")
        write_jsonl(path, units)
        print(f"Reusing {len(units)} verified knowledge records", flush=True)
        return units
    mock = metadata["mode"] == "mock"
    if mock:
        chunks = fixture_units()
    else:
        chunks, missing = collect(args.sources, root / "source_cache", args.download, args.workers)
        if missing:
            raise ValueError(f"{len(missing)} configured remote sources are not cached. Run sources --download with this run directory.")
        if len(chunks) < config["unit_minimum"]:
            raise ValueError(f"Only {len(chunks)} source segments are available, below the minimum {config['unit_minimum']}. Review the source manifest.")
    write_jsonl(root / "source_segments.jsonl", chunks)
    print(f"Annotating {len(chunks)} source segments until the corpus is filled", flush=True)
    annotated, failed = annotate(client, config, chunks, args.workers)
    write_jsonl(root / "knowledge_rejections.jsonl", failed)
    if not mock and len(annotated) < config["unit_minimum"]:
        raise ValueError(f"Only {len(annotated)} units passed. Review knowledge_rejections.jsonl or add valid sources.")
    units = split_units(annotated, config["split_weights"], config["seed"])
    write_jsonl(path, units)
    return units


def reuse_metadata(origin, root, metadata, config):
    origin = origin.resolve()
    if origin == root:
        raise ValueError("Reuse knowledge from a different completed run")
    previous = read_json(origin / "run.json")
    if previous["mode"] != "live" or previous.get("sources_file_hash") != metadata["sources_file_hash"]:
        raise ValueError("Reused knowledge requires a live run with the same source manifest")
    path = origin / "knowledge_units.jsonl"
    units = read_jsonl(path)
    if not config["unit_minimum"] <= len(units) <= config["unit_maximum"] or len({unit["unit_id"] for unit in units}) != len(units):
        raise ValueError("Reused knowledge count or IDs do not match corpus requirements")
    checked = split_units(units, config["split_weights"], config["seed"])
    def placement(rows):
        return {u["unit_id"]: (u["split"], u["split_group"]) for u in rows}
    if placement(units) != placement(checked):
        raise ValueError("Reused knowledge split membership does not match this configuration")
    return {"file": str(path), "hash": digest(units), "units": len(units)}


def generate(args, root):
    config = read_json(args.config)
    if args.sft_only:
        config["preference_fraction"] = 0
        config["targets"]["preference"] = {k: 0 for k in config["split_weights"]}
        config["sft_only"] = True
    mock = args.command == "demo"
    if mock:
        client, ledger, providers = MockClient(), None, None
    else:
        gen = provider_config(args.provider)
        judge = provider_config(args.judge_provider or args.provider)
        ledger_path = args.ledger_file.resolve(strict=True) if args.ledger_file else root / "api.sqlite"
        scope = digest(str(root)) if ledger_path != root / "api.sqlite" else ""
        ledger = Ledger(ledger_path, args.budget, scope)
        try:
            client = LiveClient(ledger, gen, judge)
        except BaseException:
            ledger.close()
            raise
        providers = {"generator": gen, "judge": judge}
    pilot = args.command == "pilot"
    stats = None
    try:
        metadata = metadata_for(args, config, client, providers)
        metadata_path = root / "run.json"
        if not mock and scope:
            metadata["ledger"] = {"file": str(ledger_path), "scope": scope}
        if not mock and args.reuse_knowledge_from:
            metadata["reused_knowledge"] = reuse_metadata(args.reuse_knowledge_from, root, metadata, config)
        if metadata_path.exists() and read_json(metadata_path) != metadata:
            raise ValueError("This run directory belongs to different code, prompts, sources, configuration or provider settings. Use a new directory.")
        write_json(metadata_path, metadata)
        write_json(root / "last_stage.json", {"pilot": pilot, "budget": ledger.budget if ledger else None})
        for prompt in sorted((ROOT / "prompts").glob("*.txt")):
            atomic_text(root / "prompt_snapshots" / prompt.name, prompt.read_text(encoding="utf-8"))
        write_json(root / "project.snapshot.json", config)
        if not mock:
            write_json(root / "sources.snapshot.json", read_json(args.sources))
        units = prepare_units(args, root, config, metadata, client)
        by_id = {row["unit_id"]: row for row in units}
        offset = 0
        for wave in sorted(root.glob("wave_*.json")):
            plans = read_json(wave)
            offset += len(plans)
            run_wave(client, config, [(by_id[p["unit_id"]], p) for p in plans], root / "scenarios", args.workers)
        if mock or pilot:
            max_scenes = args.scenes
            wave_size = min(80 if pilot else 40, args.scenes)
        else:
            max_scenes = args.max_scenes
            wave_size = args.wave_size
        while True:
            stats = summarize(root, metadata, config, ledger, pilot)
            if offset >= max_scenes or (not pilot and not mock and stats["targets_met"]):
                break
            count = min(wave_size, max_scenes - offset)
            if args.sft_only and not (pilot or mock) and offset >= args.initial_scenes:
                mix = {key: max(0, config["targets"]["sft"][key] - counts["sft"]["count"])
                       for key, counts in stats["splits"].items()}
                operators, fraction = None, 0
            elif pilot or mock or offset < args.initial_scenes:
                mix, operators, fraction = None, None, None
            else:
                sft_rate = max(stats.get("sft_eligible_yield") or 0, 0.1)
                pair_rate = max(stats.get("preference_pair_yield") or 0, 0.1)
                sft_need = {split: max(0, config["targets"]["sft"][split] - counts["sft"]["count"]) / sft_rate
                            for split, counts in stats["splits"].items()}
                pair_need = {split: max(0, config["targets"]["preference"][split] - counts["preference"]["count"]) / pair_rate
                             for split, counts in stats["splits"].items()}
                mix = {split: max(sft_need[split], pair_need[split] / config["preference_fraction"]) for split in sft_need}
                fraction = (min(1, max(config["preference_fraction"], sum(pair_need.values()) / max(1, sum(sft_need.values()))))
                            if any(pair_need.values()) else 0)
                if not any(mix.values()):
                    mix = None
                operators = {}
                for split, counts in stats["splits"].items():
                    quotas = allocate(config["targets"]["preference"][split], config["operator_weights"])
                    available = counts["preference"]["operators"]
                    operators[split] = {key: max(0, quota - available.get(key, 0)) for key, quota in quotas.items()}
                    if not any(operators[split].values()):
                        operators[split] = None
            wave = list(plan_wave(units, config, count, offset, mix, operators, pilot, fraction))
            write_json(root / f"wave_{offset:07d}.json", [plan for _, plan in wave])
            print(f"Running scenarios {offset + 1}–{offset + count} ({metadata['mode']})", flush=True)
            run_wave(client, config, wave, root / "scenarios", args.workers)
            offset += count
        print_results(root, stats)
        if args.command == "run" and not stats["targets_met"]:
            print("Targets not reached within the configured scenario limit.", file=sys.stderr)
            return 2
        return 0
    except (BudgetReached, ServiceError) as exc:
        if (root / "knowledge_units.jsonl").exists():
            stats = summarize(root, metadata, config, ledger, pilot)
            print_results(root, stats)
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        if ledger:
            ledger.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="NLP teaching data synthesis and selection")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("sources", "demo", "pilot", "run", "audit"):
        cmd = commands.add_parser(name)
        default = "demo" if name == "demo" else "live"
        cmd.add_argument("--run-dir", type=Path, default=ROOT / "runs" / default)
        if name != "audit":
            cmd.add_argument("--config", type=Path, default=CONFIG)
            cmd.add_argument("--sources", type=Path, default=MANIFEST)
            cmd.add_argument("--workers", type=count_type, default=4)
            cmd.add_argument("--download", action="store_true")
        if name in ("pilot", "run", "demo"):
            cmd.add_argument("--sft-only", action="store_true", help="Generate only the SFT pool for separate preference construction")
        if name in ("pilot", "run"):
            cmd.add_argument("--provider", choices=("dashscope", "dashscope-plus", "deepseek"), default="dashscope")
            cmd.add_argument("--judge-provider", choices=("dashscope", "dashscope-plus", "deepseek"))
            cmd.add_argument("--budget", type=budget_type, required=True, help="Cumulative estimated maximum in the provider currency")
            cmd.add_argument("--ledger-file", type=Path, help="Use an existing ledger to share the cumulative budget across runs")
            cmd.add_argument("--reuse-knowledge-from", type=Path, help="Reuse knowledge from a compatible completed live run")
        if name in ("pilot", "demo"):
            cmd.add_argument("--scenes", type=count_type, default=80 if name == "pilot" else 30)
            cmd.set_defaults(initial_scenes=0)
        if name == "run":
            cmd.add_argument("--initial-scenes", type=count_type, default=300)
            cmd.add_argument("--max-scenes", type=count_type, default=3500)
            cmd.add_argument("--wave-size", type=count_type, default=100)
        if name == "audit":
            cmd.add_argument("--pilot", action="store_true")
    args = parser.parse_args(argv)
    if getattr(args, "workers", 1) > 32:
        parser.error("--workers must be at most 32")
    root = args.run_dir.resolve()
    try:
        with exclusive(root):
            if args.command == "sources":
                candidates, missing = collect(args.sources, root / "source_cache", args.download, args.workers)
                write_jsonl(root / "source_segments.jsonl", candidates)
                print(f"{len(candidates)} usable segments, {len(missing)} uncached sources")
                if missing:
                    print("Uncached: " + ", ".join(missing))
                return 2 if missing else 0
            if args.command == "audit":
                metadata = read_json(root / "run.json")
                config = read_json(root / "project.snapshot.json")
                last_stage = root / "last_stage.json"
                stage = read_json(last_stage) if last_stage.exists() else {}
                ledger_spec = metadata.get("ledger", {})
                ledger_path = Path(ledger_spec.get("file", root / "api.sqlite"))
                ledger = Ledger(ledger_path.resolve(strict=True), stage.get("budget"), ledger_spec.get("scope", "")) if metadata["mode"] == "live" else None
                try:
                    pilot = args.pilot or stage.get("pilot", False)
                    stats = summarize(root, metadata, config, ledger, pilot)
                    print_results(root, stats)
                finally:
                    if ledger:
                        ledger.close()
                return 0
            return generate(args, root)
    except (OSError, ValueError, ImportError, ServiceError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
