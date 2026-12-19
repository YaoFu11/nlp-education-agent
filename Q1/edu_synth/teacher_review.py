import argparse
from collections import Counter
from pathlib import Path
from statistics import median

from .extension import TASK_MAP,plan
from .extension_review import passed,write_candidates
from .teacher import approved,order,protect,restore
from .util import digest,normalize,read_json,read_jsonl,write_json,write_jsonl


def integrity(base,row):
    for k,v in base.items():
        if k not in ("chosen","rejected") and row.get(k)!=v:
            raise ValueError("Plan mismatch: "+k)
    if "prompt" in row:
        p=row["prompt"]
        if p[:-1]!=base["history"] or p[-1]["role"]!="user" or not p[-1]["content"].startswith(base["prefix"]+"\n"):
            raise ValueError("Changed dialogue")
    for side,key in order(base).items():
        accepted="critique" in row and approved(row["critique"][side])
        if accepted:
            if row[key]!=row["drafts"][key]:
                raise ValueError("Unreviewed draft")
            _,blocks=protect(base,key)
            text=row[key]
            cursor=0
            for block in blocks.values():
                cursor=text.index(block,cursor)+len(block)
        elif row[key]!=base[key] or (row.get("votes") and row.get("route")!="original"):
            raise ValueError("Unverified alternative")


def lengths(rows):
    gaps=[len(r["chosen"])-len(r["rejected"]) for r in rows]
    ratios=[abs(g)/max(len(r["chosen"]),len(r["rejected"])) for r,g in zip(rows,gaps)]
    return dict(count=len(rows),longer=sum(g>0 for g in gaps),shorter=sum(g<0 for g in gaps),
                equal=gaps.count(0),near=sum(x<=.2 for x in ratios),median_gap=round(median(ratios),3) if ratios else None)


def balance(rows):
    retained=set()
    for task in TASK_MAP:
        group=[r for r in rows if r["task"]==task]
        shorter,longer=[],[]
        for r in group:
            a,b=len(r["chosen"]),len(r["rejected"])
            if a==b:
                retained.add(r["scenario_id"])
            else:
                (shorter if a<b else longer).append((abs(a-b)/max(a,b),r["scenario_id"]))
        count=min(len(shorter),len(longer))
        for bucket in (shorter,longer):
            retained.update(sid for _,sid in sorted(bucket)[:count])
    return retained


def describe(rows):
    return dict(total=lengths(rows),tasks={t:lengths([r for r in rows if r["task"]==t]) for t in TASK_MAP})


def review(root,units,exclusions):
    snapshot=read_json(root/"run.json")
    bases=plan(units,snapshot["seed"],True,snapshot["offset"])
    rows=read_jsonl(root/"records.jsonl")
    if digest(bases)!=snapshot["plans"] or len(bases)!=len(rows):
        raise ValueError("Plans changed")
    changed=set()
    for base,r in zip(bases,rows):
        integrity(base,r)
        if normalize(base["chosen"])!=normalize(r["chosen"]):
            changed.add(r["scenario_id"])
    report=write_candidates(root,rows,exclusions)
    choices=read_jsonl(root/"reviewed/decisions.jsonl")
    ids={d["scenario_id"] for d in choices if d["preference"]}
    eligible=[r for r in rows if r["scenario_id"] in ids]
    train=[r for r in eligible if r["split"]=="train"]
    keep=balance(train)
    report["teacher_changed_sft"]=len(changed & {d["scenario_id"] for d in choices if d["sft"]})
    report["failed_style_review"]=sum("pair_blocked" in r for r in rows)
    report["errors_by_reason"]=dict(Counter(r["error"] for r in rows if "error" in r))
    report["lengths"]=dict(original_same_ids=describe([r for r in bases if r["scenario_id"] in ids]),
                           retained=describe(eligible),train=describe(train),
                           balanced=describe([r for r in train if r["scenario_id"] in keep]))
    meta=read_jsonl(root/"reviewed/metadata/preference/train.jsonl")
    data=read_jsonl(root/"reviewed/preference/train.jsonl")
    selected=[(m,d) for m,d in zip(meta,data) if m["scenario_id"] in keep]
    write_jsonl(root/"balanced/preference/train.jsonl",[d for m,d in selected])
    write_jsonl(root/"balanced/metadata/train.jsonl",[dict(m,row=i) for i,(m,d) in enumerate(selected)])
    write_json(root/"report.json",report)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--exclusions",type=Path)
    a=p.parse_args()
    result=review(a.root,read_jsonl(a.knowledge),read_json(a.exclusions) if a.exclusions else {})
    print({k:v for k,v in result.items() if k not in ("lengths","by_task")})
    print({k:v["total"] for k,v in result["lengths"].items()})
