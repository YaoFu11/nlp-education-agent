import argparse
from collections import Counter, defaultdict
from pathlib import Path

from .extension import TASK_MAP, plan
from .util import digest, normalize, read_json, read_jsonl, write_json, write_jsonl

SPLITS=("test","validation","train")


def passed(row):
    return all(row.get("review",{}).get(k) is True for k in ("equivalent","correct","follows"))


def winners(row):
    votes=row.get("votes",[])
    if [v["side"] for v in votes]!=["A","B"]:
        return []
    return ["tie" if v["winner"]=="tie" else "chosen" if v["winner"]==v["side"] else "rejected" for v in votes]


def summarize(rows):
    votes=[winners(r) for r in rows if winners(r)]
    return dict(planned=len(rows),rewritten=sum(r.get("rewritten",False) for r in rows),
                equivalent=sum(r.get("review",{}).get("equivalent",False) for r in rows),
                eligible=sum(passed(r) for r in rows),compared=len(votes),
                consistent=sum(a==b for a,b in votes),preferred=sum(a==b=="chosen" for a,b in votes),
                matched=sum(winners(r)==["chosen","chosen"] and all(v["defect"]==r["defect"] for v in r["votes"]) for r in rows),
                errors=sum("error" in r for r in rows))


def export(root,units,exclusions):
    rows=read_jsonl(root/"records.jsonl")
    snapshot=read_json(root/"run.json")
    expected=plan(units,snapshot["seed"],snapshot.get("controlled",False))
    if digest(expected)!=snapshot["plans"] or len(expected)!=len(rows):
        raise ValueError("Changed input or incomplete run")
    for e,r in zip(expected,rows):
        if any(r.get(k)!=v for k,v in e.items()):
            raise ValueError("Locked content changed")
        if passed(r):
            p=r["prompt"]
            if p[:-1]!=e["history"] or p[-1]["role"]!="user" or not p[-1]["content"].startswith(e["prefix"]+"\n"):
                raise ValueError("Changed student evidence")
    return write_candidates(root,rows,exclusions)


def write_candidates(root,rows,exclusions):
    if not set(exclusions)<={r["scenario_id"] for r in rows}:
        raise ValueError("Unknown exclusion")
    tally=summarize(rows)
    tally["topics"]=len({x["topic"] for x in rows})
    tally["by_task"]={t:summarize([r for r in rows if r["task"]==t]) for t in TASK_MAP}
    locked=set()
    decisions=[]
    for split in SPLITS:
        data=defaultdict(list)
        meta=defaultdict(list)
        for r in rows:
            if r["split"]!=split:
                continue
            sid=r["scenario_id"]
            decision=dict(scenario_id=sid,sft=False,preference=False)
            decisions.append(decision)
            if not passed(r) or sid in exclusions:
                decision["reason"]=exclusions.get(sid,r.get("review",{}).get("reason",r.get("error")))
                continue
            prompt=r["prompt"]
            positive=dict(role="assistant",content=r["chosen"])
            negative=dict(role="assistant",content=r["rejected"])
            keys={digest(prompt),normalize(r["chosen"])}
            if keys & locked:
                decision["reason"]="duplicate"
                continue
            locked.update(keys)
            base={k:r[k] for k in ("unit_id","scenario_id","task","split_group","direction","topic")}
            meta["sft"].append(dict(base,row=len(data["sft"])))
            data["sft"].append(dict(messages=prompt+[positive]))
            decision["sft"]=True
            if winners(r)!=["chosen","chosen"] or any(v["defect"]!=r["defect"] for v in r["votes"]):
                decision["reason"]="comparison"
                continue
            if normalize(r["rejected"]) in locked:
                decision["reason"]="duplicate negative"
                continue
            locked.add(normalize(r["rejected"]))
            decision["preference"]=True
            meta["preference"].append(dict(base,row=len(data["preference"]),defect=r["defect"],
                                            reason=TASK_MAP[r["task"]][1],evidence=r["votes"][0]["reason"]))
            data["preference"].append(dict(prompt=prompt,chosen=[positive],rejected=[negative]))
        tally[split]={k:len(data[k]) for k in ("sft","preference")}
        for k in tally[split]:
            write_jsonl(root/"reviewed"/k/(split+".jsonl"),data[k])
            write_jsonl(root/"reviewed/metadata"/k/(split+".jsonl"),meta[k])
    for k in ("sft","preference"):
        ids={x["scenario_id"] for x in decisions if x[k]}
        kept=[r for r in rows if r["scenario_id"] in ids]
        tally[k]=dict(count=len(kept),multiturn=sum(bool(r["history"]) for r in kept),
                      topics=len(set(r["topic"] for r in kept)),tasks=dict(Counter(r["task"] for r in kept)))
    write_jsonl(root/"reviewed/decisions.jsonl",decisions)
    write_json(root/"reviewed/summary.json",tally)
    return tally


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--exclusions",type=Path)
    args=p.parse_args()
    print(export(args.root,read_jsonl(args.knowledge),read_json(args.exclusions) if args.exclusions else {}))
