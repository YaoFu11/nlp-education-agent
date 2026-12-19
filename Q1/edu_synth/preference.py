import argparse
import re
from .quality import checks, contradiction, contrast_flags
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .client import Ledger, LiveClient, provider_config
from .contracts import InvalidOutput, plain, require, strong
from .review import issues
from .util import ROOT, digest, normalize, read_jsonl, read_json, write_json, write_jsonl
from .__main__ import budget_type, count_type, exclusive

RULES = {
    "answer_leakage": "Give a useful hint, then disclose the requested final solution explicitly and correctly.",
    "weak_diagnosis": "Identify the wrong step and give a correction, but do not explain the underlying cause.",
    "poor_scaffolding": "Explain the principle clearly but omit the requested concrete worked example.",
    "generic_feedback": "Acknowledge the topic and give accurate high-level feedback without a concrete practice action.",
    "over_explanation": "Bury the useful next hint in a distracting long textbook digression. Do not reveal the answer."
}
TASKS = {"quiz": "answer_leakage", "hint": "over_explanation", "diagnose": "weak_diagnosis",
         "explain": "poor_scaffolding", "feedback": "generic_feedback"}


GOALS = {"diagnose": "定位第一处错误并解释原因，允许直接提供正确改法，无需纠正所有后续错误。",
         "explain": "准确解释原理，按要求给出例子，允许完整演示和给出结论。",
         "quiz": "新练习可解，给提示且不公布任何一问的最终答案。",
         "hint": "只给可执行的下一步提示，保留最终答案。",
         "feedback": "给出基于学生作答的具体可执行建议，允许说明正确做法。"}


def check(obj):
    require(all(type(obj.get(k)) is bool for k in ("facts_ok", "teaching_ok")) and plain(obj.get("reason"), 500), "invalid review")
    return obj


def verdict(obj):
    require(plain(obj.get("reason"), 500), "invalid comparison")
    if obj.get("winner") not in ("A", "B", "tie") or obj.get("defect") not in (*RULES, "other", "none"):
        return dict(obj, winner="uncertain", raw_winner=obj.get("winner"), defect="other")
    if (obj["winner"] == "tie") != (obj["defect"] == "none"):
        return dict(obj, winner="uncertain", raw_winner=obj["winner"])
    return obj


def negative(obj, item):
    text = obj.get("response")
    require(plain(text, 5000) and not issues(item["task"], text), "invalid alternative")
    require(normalize(text) != normalize(item["chosen"]), "identical alternative")
    return text.strip()


def mechanical(item):
    text, defect = item["chosen"], item["defect"]
    chunks = text.split("\n\n")
    if defect == "answer_leakage":
        return text + "\n\n答案：" + item["key"]
    if defect == "over_explanation":
        return text + "\n\n" + item["extra"]
    if defect == "weak_diagnosis" and len(chunks) == 3:
        return chunks[0] + "\n\n" + chunks[-1]
    if defect == "generic_feedback":
        return chunks[0] + "\n\n建议再复习相关资料，然后做一道类似练习巩固一下。"
    if defect == "poor_scaffolding":
        for i, chunk in enumerate(chunks[1:], 1):
            if "例子" in chunk[:18] or chunk.startswith("假设"):
                return "\n\n".join(chunks[:i])
    return chunks[0]


def pool(sources, selection):
    result, seen, placement = [], set(), {}
    for directory in sources:
        units = {u["unit_id"]: u for u in read_jsonl(directory.parent / "knowledge_units.jsonl")}
        for path in sorted((directory / "sft").glob("*.jsonl")):
            rows, metadata = read_jsonl(path), read_jsonl(directory / "metadata/sft" / path.name)
            if len(rows) != len(metadata):
                raise ValueError("Metadata length mismatch")
            for i, (row, m) in enumerate(zip(rows, metadata)):
                sid, task = m["scenario_id"], m["task"]
                if task not in TASKS or (selection is not None and sid not in selection):
                    continue
                unit = units[m["unit_id"]]
                if sid in seen or m["row"] != i or unit["split"] != path.stem or unit["split_group"] != m["split_group"]:
                    raise ValueError("Duplicate or inconsistent source mapping")
                for k in ("unit_id", "split_group"):
                    if placement.setdefault((k, m[k]), path.stem) != path.stem:
                        raise ValueError("Split conflict")
                seen.add(sid)
                msgs = row["messages"]
                if not strong(m["judgment"], 8) or msgs[-1]["role"] != "assistant" or issues(task, msgs[-1]["content"]):
                    raise ValueError("Pool contains an ineligible response")
                item = dict(scenario_id=sid, split=path.stem, unit_id=m["unit_id"], split_group=m["split_group"],
                            task=task, prompt=msgs[:-1], chosen=msgs[-1]["content"], source=unit["content"],
                            defect=TASKS[task], origin=str(path), row=i)
                if selection is not None:
                    for k in ("key", "extra"):
                        if k in selection[sid]:
                            item[k] = selection[sid][k]
                result.append(item)
    if not result or (selection is not None and seen != set(selection)):
        raise ValueError("No matching data or incomplete selection")
    return result


def evaluate(client, item, rejected):
    info = dict(dialogue=item["prompt"], textbook=item["source"], task_rule=GOALS[item["task"]])
    fact = client.call("pool_check", dict(info, reply=rejected), 450, check)
    votes = []
    for side in ("A", "B"):
        replies = {side: item["chosen"], "B" if side == "A" else "A": rejected}
        vote = client.call("compare", {"dialogue": item["prompt"], "replies": replies}, 400, verdict)
        votes.append(dict(vote, chosen_side=side, mapped=vote["winner"] if vote["winner"] in ("tie", "uncertain") else
                          "chosen" if vote["winner"] == side else "rejected"))
    accepted = fact["facts_ok"] and all(v["mapped"] == "chosen" and v["defect"] == item["defect"] for v in votes)
    return dict(rejected=rejected, assessment=fact, votes=votes, accepted=accepted,
                consistent=votes[0]["mapped"] != "uncertain" and votes[0]["mapped"] == votes[1]["mapped"])


def rewrite(flash, item):
    if item["defect"] in ("answer_leakage", "over_explanation"):
        instruction = ("只解答教师刚出的题目，先列出给定条件，再写准确的计算步骤及最终答案。"
                       if item["defect"] == "answer_leakage" else
                       "围绕同一教材概念补充150至250字基础背景。故意展开与当前推导步骤关联很弱的内容，不要给出推导答案，不要引入其他领域。")
        extra = flash.call("supplement", dict(reply=item["chosen"], instruction=instruction), 850,
                           lambda obj: negative(obj, item))
        return negative({"response": item["chosen"] + "\n\n" + extra}, item)
    request = dict(dialogue=item["prompt"], textbook=item["source"], chosen=item["chosen"], change=RULES[item["defect"]])
    if item["task"] == "diagnose":
        request["format"] = "仅写错误所在位置和正确做法，不保留任何解释段落。不要用 corrected_step 等字段标签。"
    if item["task"] == "explain":
        request["format"] = "保留理论解释，去掉具体例子。不得新增结论或做绝对化推断。"
    return flash.call("negative", request, 1450, lambda x: negative(x, item))


def rewrite_checked(flash, item):
    text = item["chosen"]
    request = dict(chosen=text, textbook=item["source"], change=RULES[item["defect"]])
    stem = ""
    if item["task"] == "quiz":
        stem = re.split(r"(?:\*\*|【)?提示(?:】|[:：])", text, maxsplit=1)[0].strip()
        request.update(stem=stem, change="Keep the full original exercise and replace the hint with its short correct answer.")
    else:
        request["dialogue"] = item["prompt"]
        if item["task"] == "hint":
            size = len(normalize(text))
            request["change"] = f"限定总长 {size + 6} 至 {2 * size} 个字。先用一个简短的次要知识点分散注意，再换句话给原提示。不增加例子或历史沿革，不泄题。"

    def validate(obj):
        reply = negative(obj, item)
        if stem and not reply.startswith(stem):
            raise InvalidOutput("changed exercise")
        require(not checks(item["task"], reply), "failed quality checks")
        require(not re.search("不再举例|不举例|不再通过|故意|关联很弱|省略例子", reply), "explicit manipulation")
        short, long = sorted((len(normalize(text)), len(normalize(reply))))
        require(short >= long * 0.4, "length mismatch")
        return reply

    return flash.call("quality_negative", request, 1200, validate)


def fact_probe(plus, item, text):
    def validate(obj):
        require(type(obj.get("verified")) is bool and plain(obj.get("evidence"), 500), "missing fact evidence")
        if obj["verified"] and contradiction(obj["evidence"]):
            return dict(obj, verified=False, conflicting_verdict=True)
        return obj
    return plus.call("fact_probe", dict(dialogue=item["prompt"], textbook=item["source"], reply=text), 550, validate)


def audit_pair(plus, item, result):
    if not result["assessment"]["facts_ok"] or not all(v["mapped"] == "chosen" for v in result["votes"]):
        result["accepted"] = False
        return
    side = "A" if int(digest(item["scenario_id"])[0], 16) % 2 else "B"
    replies = {side:item["chosen"], "B" if side == "A" else "A":result["rejected"]}

    def validate(obj):
        require(all(type(obj.get(k)) is bool for k in ("facts_A", "facts_B", "isolated")), "invalid audit")
        require(obj.get("winner") in ("A","B","tie") and obj.get("defect") in (*RULES,"other","none"), "invalid audit choice")
        require(plain(obj.get("reason"), 500), "missing evidence")
        return obj

    audit = plus.call("quality_audit", dict(dialogue=item["prompt"], textbook=item["source"], replies=replies), 650, validate)
    result["audit"] = dict(audit, chosen_side=side)
    result["label_dispute"] = not result["accepted"]
    result["accepted"] = (audit["facts_A"] and audit["facts_B"] and audit["isolated"]
                          and audit["winner"] == side and audit["defect"] == item["defect"])


def trial(item, flash, plus, experiment, strict=False):
    result = {"item": item, "groups": {}}
    try:
        if strict and checks(item["task"], item["chosen"]):
            result["blocked"] = checks(item["task"], item["chosen"])
            return result
        approved = plus.call("pool_check", dict(dialogue=item["prompt"], textbook=item["source"], task_rule=GOALS[item["task"]], reply=item["chosen"]), 450, check)
        result["chosen_check"] = approved
        if not approved["facts_ok"] or not approved["teaching_ok"]:
            return result
        if strict:
            result["chosen_facts"] = fact_probe(plus, item, item["chosen"])
            if not result["chosen_facts"]["verified"]:
                return result
        variants = {}
        if experiment:
            variants["A"] = (flash, negative({"response": mechanical(item)}, item))
        try:
            alternative = rewrite_checked(flash, item) if strict else rewrite(flash, item)
            if experiment:
                variants["B"] = (flash, alternative)
            variants["C"] = (plus, alternative)
        except InvalidOutput as exc:
            result["error"] = str(exc)
        for group, (judge, text) in variants.items():
            try:
                outcome = evaluate(judge, item, text)
                if strict:
                    outcome["contrast_flags"] = contrast_flags(item["task"], text)
                    if outcome["contrast_flags"]:
                        outcome["accepted"] = False
                    elif outcome["assessment"]["facts_ok"] and all(v["mapped"] == "chosen" for v in outcome["votes"]):
                        outcome["rejected_facts"] = fact_probe(plus, item, text)
                        if not outcome["rejected_facts"]["verified"]:
                            outcome["accepted"] = False
                        else:
                            audit_pair(plus, item, outcome)
                result["groups"][group] = outcome
            except InvalidOutput as exc:
                result.setdefault("group_errors", {})[group] = str(exc)
    except InvalidOutput as exc:
        result["error"] = str(exc)
    return result


def export(records, root, groups):
    report = {"planned": len(records), "errors": sum("error" in r or "group_errors" in r for r in records), "groups": {}}
    for g in groups:
        available = [(r["item"], r["groups"][g]) for r in records if g in r["groups"]]
        accepted = [(i, v) for i, v in available if v["accepted"]]
        report["groups"][g] = dict(compared=len(available), accepted=len(accepted),
            fact_pass=sum(v["assessment"]["facts_ok"] for i,v in available),
            consistent=sum(v["consistent"] for i,v in available), types=dict(Counter(i["defect"] for i,v in accepted)))
        for split in ("train", "validation", "test"):
            data, meta = [], []
            for item, result in accepted:
                if item["split"] != split:
                    continue
                meta.append(dict(row=len(data), scenario_id=item["scenario_id"], unit_id=item["unit_id"],
                                 split_group=item["split_group"], defect=item["defect"], reason=result.get("audit",result["votes"][0])["reason"]))
                data.append(dict(prompt=item["prompt"], chosen=[dict(role="assistant", content=item["chosen"])],
                                 rejected=[dict(role="assistant", content=result["rejected"])]))
            write_jsonl(root / g / "preference" / (split+".jsonl"), data)
            write_jsonl(root / g / "metadata" / (split+".jsonl"), meta)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sources", type=Path, nargs="+")
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--ledger-file", type=Path, required=True)
    parser.add_argument("--budget", type=budget_type, required=True)
    parser.add_argument("--workers", type=count_type, default=6)
    parser.add_argument("--experiment", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    if args.strict and args.experiment:
        parser.error("--strict is for C only")
    root = args.run_dir.resolve()
    items = pool(args.sources, read_json(args.selection) if args.selection else None)
    if args.experiment:
        for item in items:
            negative({"response": mechanical(item)}, item)
    groups = "ABC" if args.experiment else "C"
    providers = [provider_config(n) for n in ("dashscope", "dashscope-plus")]
    ledger_path = args.ledger_file.resolve(strict=True)
    snapshot = dict(strict=args.strict, quality=digest((ROOT/"edu_synth/quality.py").read_text()), inputs=digest(items), groups=groups, providers=providers, ledger=str(ledger_path),
                    code=digest(Path(__file__).read_text()), prompts={role:(ROOT/"prompts"/(role+".txt")).read_text()
                      for role in ("compare","negative","pool_check","supplement","quality_negative","quality_audit","fact_probe")})
    with exclusive(root):
        if (root/"experiment.json").exists() and read_json(root/"experiment.json") != snapshot:
            raise ValueError("Use a fresh directory after changes")
        write_json(root/"experiment.json",snapshot)
        ledger = Ledger(ledger_path, args.budget, digest(str(root)))
        try:
            flash, plus = [LiveClient(ledger, config) for config in providers]
            def one(item):
                path = root / "records" / (item["scenario_id"] + ".json")
                if not path.exists():
                    write_json(path, trial(item, flash, plus, args.experiment, args.strict))
                return read_json(path)
            with ThreadPoolExecutor(max_workers=min(12,args.workers)) as workers:
                records = list(workers.map(one, items))
            report = export(records, root, groups)
            if args.strict:
                approved = [r["item"] for r in records if r.get("chosen_facts", {}).get("verified")]
                report["verified_sft_candidates"] = len(approved)
                for split in ("train","validation","test"):
                    selected = [i for i in approved if i["split"] == split]
                    write_jsonl(root/"screened"/"sft"/(split+".jsonl"),
                                [dict(messages=i["prompt"]+[dict(role="assistant",content=i["chosen"])]) for i in selected])
                    write_jsonl(root/"screened"/"metadata"/(split+".jsonl"),
                                [dict(row=n, scenario_id=i["scenario_id"], unit_id=i["unit_id"], split_group=i["split_group"],
                                      task=i["task"], origin=i["origin"], source_row=i["row"]) for n,i in enumerate(selected)])
            report["billing"] = ledger.stats(cumulative=False)
            report["estimated_cny"] = round(sum(x["estimated_spend"] for x in report["billing"]),8)
            report["cumulative_cny"] = round(sum(x["estimated_spend"] for x in ledger.stats()),8)
            write_json(root/"summary.json",report)
            print({k:v for k,v in report.items() if k!="billing"})
        finally:
            ledger.close()


if __name__ == "__main__":
    main()
