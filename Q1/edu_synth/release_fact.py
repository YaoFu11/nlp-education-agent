import argparse
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,count_type,exclusive
from .client import Ledger,LiveClient,provider_config,ServiceError
from .contracts import require,plain,InvalidOutput
from .release import usable
from .util import ROOT,read_json,write_json,digest


def verify(obj):
    for k in ("dialogue_ok","A_ok","B_ok","A_spoils","B_spoils","same_task"):
        require(type(obj.get(k)) is bool,k)
    require(plain(obj.get("evidence"),550),"evidence")
    return obj


def audit(row,judge):
    side="A" if int(digest(row["id"])[-1],16)%2 else "B"
    other="B" if side=="A" else "A"
    args=dict(dialogue=row["prompt"],A=row["chosen"] if side=="A" else row["rejected"],
              B=row["rejected"] if side=="A" else row["chosen"])
    result=judge.call("release_fact",args,440,verify)
    sft=result["dialogue_ok"] and result[side+"_ok"] and not result[side+"_spoils"]
    return dict(id=row["id"],input=digest(row),side=side,review=result,sft=sft,pair=sft and result[other+"_ok"] and result["same_task"])


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    p.add_argument("--workers",type=count_type,default=24)
    p.add_argument("--until",type=int,default=0)
    args=p.parse_args()
    root=args.root.resolve()
    target=root/"fact"
    if read_json(root/"run.json")["ledger"]!=str(args.ledger.resolve(strict=True)):
        raise ValueError("Ledger mismatch")
    with exclusive(target):
        ledger=Ledger(args.ledger,args.budget,digest(str(target)))
        try:
            client=LiveClient(ledger,provider_config("dashscope-plus"))
            write_json(target/"run.json",dict(prompt=(ROOT/"prompts/release_fact.txt").read_text(),model=client.models()))
            def run(f):
                out=target/"records"/f.name
                r=read_json(f)
                if usable(r) and not out.exists():
                    try:
                        write_json(out,audit(r,client))
                    except (ServiceError,InvalidOutput):
                        return False
                return True
            seen=set()
            last=time.monotonic()
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                while True:
                    files=set((root/"records").glob("nlp_*.json"))
                    pending=sorted(files-seen)
                    if pending:
                        last=time.monotonic()
                        results=list(pool.map(run,pending))
                        seen.update(pending)
                        print(len(seen),"processed",results.count(False),"errors",flush=True)
                    if len(seen)>=args.until or time.monotonic()-last>120:
                        break
                    if not pending:
                        time.sleep(4)
        finally:
            write_json(target/"billing.json",dict(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8)))
            ledger.close()


if __name__=="__main__":
    main()
