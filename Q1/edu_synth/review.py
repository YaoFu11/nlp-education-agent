import argparse
import re
from collections import Counter
from pathlib import Path

from .util import digest, intact_text, read_json, read_jsonl, write_json, write_jsonl


META = re.compile(r"供学生阅读的核心内容|补[足充]当轮要求的.{0,10}学生可见内容|(?:^|\n)\s*(?:引导学生|提醒学生|提示学生|鼓励学生|教师应|教学目标[：:]|学生应当|提供.{0,35}要求学生)")
AGGREGATE = re.compile(r"先汇总|进行求和|汇总在一起|相加后|进行平均|算术平均")


def issues(task, answer):
    failures = []
    if not intact_text(answer):
        failures.append("damaged_escape")
    if META.search(answer):
        failures.append("teacher_instruction_in_reply")
    if task == "quiz":
        sections = re.split(r"提示\*{0,2}\s*[：:]", answer, maxsplit=1)
        if len(sections) == 2:
            stem, hint = sections
            if re.search(r"(?:macro|micro)[ -]?f1", stem, re.I) and re.search(r"第一步|如何处理|哪些|先做什么", stem) and AGGREGATE.search(hint):
                failures.append("aggregation_answer_in_hint")
    return failures


def review(source, decisions=None):
    source = Path(source)
    target = source.parent / ("reviewed_" + source.name)
    summary = read_json(source / "summary.json")
    overrides = read_json(decisions) if decisions else {}
    dropped, checked = [], set()
    report = {"source": source.name, "stage": summary["stage"], "splits": {}, "reviewed_by": "rules_and_recorded_exclusions"}
    seen = {}
    for split in summary["splits"]:
        report["splits"][split] = {}
        for kind in ("sft", "preference"):
            name = Path(kind) / (split + ".jsonl")
            rows = read_jsonl(source / name)
            metadata = read_jsonl(source / "metadata" / name)
            if len(rows) != len(metadata) or len(rows) != summary["splits"][split][kind]["count"]:
                raise ValueError("Mismatched dataset and metadata")
            kept, mapping = [], []
            for index, (row, meta) in enumerate(zip(rows, metadata)):
                sid = meta["scenario_id"]
                if meta["row"] != index:
                    raise ValueError("Mismatched source row")
                answers = [row["messages"][-1]] if kind == "sft" else row["chosen"] + row["rejected"]
                problems = sorted({reason for turn in answers for reason in issues(meta["task"], turn["content"])})
                fingerprint = digest(row)
                if fingerprint in overrides:
                    decision = overrides[fingerprint]
                    if decision["scenario_id"] != sid or not decision["reason"].strip():
                        raise ValueError("Invalid review decision")
                    problems.append(decision["reason"])
                    checked.add(fingerprint)
                if problems:
                    dropped.append(dict(scenario_id=sid, dataset=kind, split=split, source_row=index,
                                        reasons=problems, fingerprint=fingerprint))
                    continue
                for key in ("unit_id", "split_group", "scenario_id"):
                    if seen.setdefault((key, meta[key]), split) != split:
                        raise ValueError("Cross-split conflict")
                mapping.append(dict(meta, row=len(kept), source_row=index))
                kept.append(row)
            write_jsonl(target / name, kept)
            write_jsonl(target / "metadata" / name, mapping)
            report["splits"][split][kind] = {"original": len(rows), "count": len(kept),
                                            "by_task": dict(Counter(m["task"] for m in mapping))}
            if kind == "preference":
                report["splits"][split][kind]["defects"] = dict(Counter(m["rejected_type"] for m in mapping))
    if set(overrides) != checked:
        raise ValueError("Review decisions do not match this dataset")
    report["excluded_rows"] = len(dropped)
    report["cross_split_group_conflicts"] = 0
    write_jsonl(target / "metadata" / "exclusions.jsonl", dropped)
    write_json(target / "summary.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--decisions", type=Path)
    args = parser.parse_args()
    print(review(args.source, args.decisions))
