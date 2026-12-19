import argparse
from pathlib import Path

from .structured import TASKS, verify, Case, render
from .util import digest, normalize, read_jsonl, write_json, write_jsonl


def review(root):
    rows = read_jsonl(root/"records.jsonl")
    order = ["test", "validation", "train"]
    seen, groups, decisions = set(), {}, []
    data = {s:[] for s in order}
    meta = {s:[] for s in order}
    for r in sorted(rows, key=lambda r:order.index(r["item"]["split"])):
        i=r["item"]
        split=i["split"]
        if groups.setdefault(i["split_group"],split)!=split:
            raise ValueError("Source split conflict")
        case=Case(**r["case"])
        verify(r["topic"],r["n"],case)
        sid=i["scenario_id"]
        expected=(i["prompt"],i["chosen"],r["rejected"])
        if sid!="scene_"+digest(i["prompt"])[:20] or not any(expected==render(r["topic"],i["task"],case,j) for j in (0,1)):
            raise ValueError("Unexpected task or response")
        votes=r["groups"].get("C",{}).get("votes",[])
        defect,reason=TASKS[i["task"]]
        accepted=([v["chosen_side"] for v in votes]==["A","B"] and
                  all(v["winner"]==v["chosen_side"] and v["defect"]==defect for v in votes))
        keys={digest(i["prompt"]),normalize(i["chosen"]),normalize(r["rejected"])}
        status="blind_reject" if not accepted else "duplicate" if keys & seen else "keep"
        decisions.append(dict(scenario_id=sid,status=status,split=split,task=i["task"]))
        if status!="keep":
            continue
        seen.update(keys)
        meta[split].append(dict(row=len(data[split]),scenario_id=sid,unit_id=i["unit_id"],split_group=i["split_group"],
                                task=i["task"],defect=defect,reason=reason))
        data[split].append(dict(prompt=i["prompt"],chosen=[dict(role="assistant",content=i["chosen"])],
                                rejected=[dict(role="assistant",content=r["rejected"])]))
    target=root/"reviewed"
    for split in order:
        write_jsonl(target/"preference"/(split+".jsonl"),data[split])
        write_jsonl(target/"metadata"/(split+".jsonl"),meta[split])
    write_jsonl(target/"decisions.jsonl",decisions)
    summary={split:len(data[split]) for split in order}
    write_json(target/"summary.json",summary)
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    print(review(parser.parse_args().root))
