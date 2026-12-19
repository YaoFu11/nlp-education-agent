import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,exclusive
from .client import Ledger,LiveClient,provider_config
from .contracts import InvalidOutput
from .extension import plan,ballot,validation
from .teacher_review import integrity
from .util import digest,read_json,read_jsonl,write_json,write_jsonl
from .workload import compare_levels


def restore_original(base,previous,plus):
    integrity(base,previous)
    if "pair_blocked" not in previous and "error" not in previous:
        return previous
    row=dict(base,route="original",prompt=previous.get("prompt",base["history"]+[dict(role="user",content=base["prefix"]+"\n"+base["original"])]),
             rewritten=previous.get("rewritten",False))
    try:
        row["review"]=plus.call("extension_check",dict(original=row["original"],dialogue=row["prompt"],candidate=row["chosen"]),320,validation)
        if not all(row["review"][k] for k in ("equivalent","correct","follows")):
            return row
        if row["task"]=="adapt":
            row["votes"]=compare_levels(plus,row)
        else:
            votes=[]
            for side in "AB":
                replies={side:row["chosen"],"B" if side=="A" else "A":row["rejected"]}
                v=plus.call("extension_vote",dict(dialogue=row["prompt"],replies=replies),320,ballot)
                votes.append(dict(v,side=side))
            row["votes"]=votes
    except InvalidOutput as exc:
        row["error"]=str(exc)
    return row


def main():
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    p.add_argument("root",type=Path)
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--ledger-file",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    args=p.parse_args()
    root=args.root.resolve()
    snapshot=read_json(args.source/"run.json")
    rows=read_jsonl(args.source/"records.jsonl")
    bases=plan(read_jsonl(args.knowledge),snapshot["seed"],True,snapshot["offset"])
    if digest(bases)!=snapshot["plans"] or len(rows)!=len(bases) or snapshot["ledger"]!=str(args.ledger_file.resolve()):
        raise ValueError("Source mismatch")
    with exclusive(root):
        run=dict(snapshot,source=digest(rows),recovery=digest(Path(__file__).read_text()))
        if (root/"run.json").exists() and read_json(root/"run.json")!=run:
            raise ValueError("Changed source")
        write_json(root/"run.json",run)
        ledger=Ledger(args.ledger_file.resolve(strict=True),args.budget,digest(str(root)))
        try:
            plus=LiveClient(ledger,provider_config("dashscope-plus"))
            def one(pair):
                base,previous=pair
                f=root/"records"/(base["scenario_id"]+".json")
                if not f.exists():
                    write_json(f,restore_original(base,previous,plus))
                return read_json(f)
            with ThreadPoolExecutor(max_workers=12) as pool:
                result=list(pool.map(one,zip(bases,rows)))
            write_jsonl(root/"records.jsonl",result)
        finally:
            costs=dict(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8),
                       cumulative=round(sum(x["estimated_spend"] for x in ledger.stats()),8))
            write_json(root/"billing.json",costs)
            print(costs)
            ledger.close()


if __name__=="__main__":
    main()
