from collections import Counter, defaultdict

from .contracts import strong
from .semantic import SemanticIndex
from .util import SimilarityIndex, allocate, digest, normalize, write_json, write_jsonl


def fingerprint(row):
    return "\n".join(turn["content"] for turn in row["prompt"] if turn["role"] == "user")


def select_balanced(pool, limit, config, kind="sft"):
    if limit <= 0:
        return []
    ordered = sorted(pool, key=lambda row: (-row["rank"], row["record"]["plan"]["scenario_id"]))
    if kind == "preference" and config.get("operator_weights"):
        categories = defaultdict(list)
        for item in ordered:
            categories[item["item"].get("contrast_operator")].append(item)
        quotas = allocate(limit, config["operator_weights"])
        chosen = []
        for operator, quota in quotas.items():
            chosen.extend(select_balanced(categories[operator], quota, config))
        ids = {item["record"]["plan"]["scenario_id"] for item in chosen}
        chosen.extend(select_balanced([item for item in ordered if item["record"]["plan"]["scenario_id"] not in ids],
                                      limit - len(chosen), config))
        return chosen
    tasks = allocate(limit, config["task_weights"])
    groups = defaultdict(list)
    for item in ordered:
        groups[item["record"]["plan"]["task"]].append(item)
    chosen = []
    for task, quota in tasks.items():
        candidates = groups[task]
        need = allocate(quota, config["difficulty_weights"])
        for difficulty, count in need.items():
            through = [row for row in candidates if row["record"]["plan"]["difficulty"] == difficulty][:count]
            chosen.extend(through)
        ids = {row["record"]["plan"]["scenario_id"] for row in chosen}
        remaining = quota - sum(row["record"]["plan"]["task"] == task for row in chosen)
        chosen.extend([row for row in candidates if row["record"]["plan"]["scenario_id"] not in ids][:remaining])
    ids = {row["record"]["plan"]["scenario_id"] for row in chosen}
    chosen.extend([row for row in ordered if row["record"]["plan"]["scenario_id"] not in ids][:limit - len(chosen)])
    return chosen


def export_dataset(records, units, config, directory, mode, spend, minimums_override=None, semantic=None):
    thresholds = config["thresholds"]
    targets = minimums_override or config["targets"]
    by_sft, by_pref = defaultdict(list), defaultdict(list)
    drop = Counter()
    audits = []
    checked = sorted(records, key=lambda row: (row["plan"]["split"] != "train", row["plan"]["split"], row["plan"]["scenario_id"]))
    fingerprints = SimilarityIndex(thresholds["near_duplicate"])
    exact = {}
    exact_prompts = {}
    split_lookup = {}
    semantic_cfg = config.get("semantic_dedup", {})
    semantic_model = semantic_cfg.get("local_model")
    if semantic is None and mode == "live" and semantic_model:
        semantic = SemanticIndex((fingerprint(row) for row in checked if row.get("prompt")), semantic_model, semantic_cfg["threshold"])
    profile_lookup = {}
    for row in checked:
        plan = row["plan"]
        split = plan["split"]
        sid = plan["scenario_id"]
        if not row["scenario"]["usable"]:
            drop["invalid_scenario"] += 1
            audits.append({"scenario_id": sid, "action": "discard", "reason": row["scenario"]["reason"]})
            continue
        shash = digest(normalize(fingerprint(row)))
        full_prompt_hash = digest([(turn["role"], normalize(turn["content"])) for turn in row["prompt"]])
        exact_question = exact.get(shash)
        reference = exact_prompts.get(full_prompt_hash)
        if not reference and exact_question and split_lookup[exact_question] != split:
            reference = exact_question
        if not reference:
            reference = fingerprints.match(fingerprint(row), lambda other: split_lookup[other] != split)
        if not reference and semantic is not None:
            reference = semantic.match(fingerprint(row), lambda other: split_lookup[other] != split)
        promising = [r for r in row["candidates"] if not r.get("variant", "").startswith("contrast_") and
                     strong(r["judgment"], thresholds["sft_score"])]
        if not promising and not row["pair"]:
            drop["no_accepted_response"] += 1
            audits.append({"scenario_id": sid, "action": "discard", "reason": "no accepted response"})
            continue
        if reference:
            reason = "cross_split_duplicate" if split_lookup[reference] != split else "exact_duplicate"
            drop[reason] += 1
            audits.append({"scenario_id": sid, "action": "discard", "reason": reason, "match": reference})
            continue
        exact.setdefault(shash, sid)
        exact_prompts[full_prompt_hash] = sid
        split_lookup[sid] = split
        fingerprints.add(sid, fingerprint(row))
        profile_lookup[sid] = (plan["task"], plan["difficulty"], plan["student_level"], plan["multiturn"])
        if semantic is not None:
            semantic.add(sid, fingerprint(row))
        if promising:
            best = max(promising, key=lambda item: (item["judgment"]["score"], -item["judgment"]["redundancy"], item["id"]))
            by_sft[split].append({"record": row, "item": best, "rank": best["judgment"]["score"] - 0.12 * best["judgment"]["redundancy"]})
        if row["pair"]:
            pair = row["pair"]
            by_pref[split].append({"record": row, "item": pair, "rank": pair["chosen_score"] - 0.1 * abs(pair["margin"] - 2)})
    summary = {"mode": mode, "api_generated": mode == "live", "targets_met": True, "training_minimum_met": False,
               "units": len(units), "units_by_split": dict(Counter(unit["split"] for unit in units)),
               "scenarios_processed": len(records), "candidates_scored": sum(len(row["candidates"]) for row in records),
               "scenarios_with_pair": sum(bool(row["pair"]) for row in records),
               "scenario_reviews": {
                   "reviewed": sum("scene_review" in row for row in records),
                   "failures_by_check": dict(Counter(key for row in records for key, value in row.get("scene_review", {}).items() if value is False and key not in row["scene_review"].get("not_applicable", []))),
                   "repair_attempted": sum(row.get("scene_repair_attempted", False) for row in records),
                   "repaired": sum(len(row.get("scene_attempts", [])) > 1 and row["scenario"]["usable"] for row in records),
               },
               "exercise_reviews": {
                   "reviewed": sum(bool(item.get("exercise_review")) for row in records for item in row["candidates"]),
                   "failures_by_check": dict(Counter(key for row in records for item in row["candidates"]
                                                     for key, value in (item.get("exercise_review") or {}).items() if value is False))
               },
               "preference_status": dict(Counter(row.get("preference_status", "not_recorded") for row in records if row["plan"]["preference"])),
               "pair_selection_rules": dict(Counter(row["pair"].get("selection_rule", "original") for row in records if row["pair"])),
               "drop_reasons": dict(drop), "splits": {}, "billing": spend,
               "deduplication": "character_trigrams_and_local_embeddings" if semantic is not None else "character_trigrams"}
    indices = {"sft": {}, "preference": {}}
    for split in config["split_weights"]:
        summary["splits"][split] = {}
        for kind, pool in (("sft", by_sft[split]), ("preference", by_pref[split])):
            index = SimilarityIndex(thresholds["near_duplicate"])
            profiles = {}
            diverse = []
            for data in sorted(pool, key=lambda row: (-row["rank"], row["record"]["plan"]["scenario_id"])):
                row = data["record"]
                plan = row["plan"]
                key = plan["scenario_id"]
                profile = (plan["task"], plan["difficulty"], plan["student_level"], plan["multiturn"])
                prior = index.match(fingerprint(row), lambda other: profiles[other] == profile)
                if not prior and semantic is not None:
                    prior = semantic.match(fingerprint(row), lambda other: other in profiles and profile_lookup[other] == profile)
                if prior:
                    drop[kind + "_near_duplicate"] += 1
                    audits.append({"scenario_id": key, "dataset": kind, "action": "discard", "reason": "near_duplicate", "match": prior})
                    continue
                index.add(key, fingerprint(row))
                profiles[key] = profile
                diverse.append(data)
            picked = select_balanced(diverse, targets[kind][split], config, kind)
            train, meta = [], []
            for data in picked:
                record, item = data["record"], data["item"]
                sid = record["plan"]["scenario_id"]
                if kind == "sft":
                    train.append({"messages": record["prompt"] + [{"role": "assistant", "content": item["response"]}]})
                    extra = {key: item.get(key) for key in ("id", "strategy", "judgment", "revised_from", "calculation_check", "exercise_review")}
                else:
                    train.append({"prompt": record["prompt"], "chosen": [{"role": "assistant", "content": item["chosen"]}],
                                  "rejected": [{"role": "assistant", "content": item["rejected"]}]})
                    extra = {key: val for key, val in item.items() if key not in ("chosen", "rejected")}
                meta.append({"row": len(train) - 1, "scenario_id": sid, "unit_id": record["plan"]["unit_id"],
                             "split_group": record["plan"]["split_group"], "module": record["module"],
                             "difficulty": record["plan"]["difficulty"], "task": record["plan"]["task"],
                             "task_focus": record["scenario"].get("task_focus"),
                             "adaptation": record["plan"].get("adaptation"),
                             "source": record["source"], "score_variance": record["score_variance"],
                             "initial_state": record["scenario"]["initial_state"], "observed_state": record["scenario"]["current_state"], **extra})
                audits.append({"scenario_id": sid, "dataset": kind, "action": "selected"})
            selected_ids = {item["record"]["plan"]["scenario_id"] for item in picked}
            for data in diverse:
                sid = data["record"]["plan"]["scenario_id"]
                if sid not in selected_ids:
                    audits.append({"scenario_id": sid, "dataset": kind, "action": "not_selected", "reason": "quota_or_rank"})
            indices[kind][split] = meta
            write_jsonl(directory / kind / (split + ".jsonl"), train)
            write_jsonl(directory / "metadata" / kind / (split + ".jsonl"), meta)
            summary["splits"][split][kind] = {
                "target": targets[kind][split], "count": len(train), "eligible": len(diverse),
                "by_task": dict(Counter(row["record"]["plan"]["task"] for row in picked)),
                "by_difficulty": dict(Counter(row["record"]["plan"]["difficulty"] for row in picked)),
                "by_module": dict(Counter(row["record"]["module"] for row in picked)),
                "multiturn": sum(row["record"]["plan"]["multiturn"] for row in picked),
                "negative_types": dict(Counter(row["item"].get("rejected_type") for row in picked)) if kind == "preference" else {},
                "operators": dict(Counter(row["item"].get("contrast_operator", "unspecified") for row in picked)) if kind == "preference" else {},
                "operator_attempts": dict(Counter(row["plan"].get("contrast_operator", "unspecified") for row in checked
                                                  if row["plan"]["split"] == split and row["plan"]["preference"])) if kind == "preference" else {},
            }
            if len(train) < targets[kind][split]:
                summary["targets_met"] = False
    seen = defaultdict(set)
    for groups in indices.values():
        for split, rows in groups.items():
            for row in rows:
                for field in ("unit_id", "split_group", "scenario_id"):
                    seen[(field, row[field])].add(split)
    leaked = sum(len(splits) > 1 for splits in seen.values())
    if leaked:
        raise ValueError("Data leakage across split groups")
    summary["cross_split_group_conflicts"] = leaked
    summary["drop_reasons"] = dict(drop)
    summary["training_minimum_met"] = mode == "live" and summary["splits"]["train"]["sft"]["count"] >= 1000 and summary["splits"]["train"]["preference"]["count"] >= 500
    write_jsonl(directory / "metadata" / "selection.jsonl", audits)
    write_json(directory / "summary.json", summary)
    return summary
