import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type, exclusive
from .client import Ledger, LiveClient, provider_config
from .extension_review import passed,winners
from .util import digest,read_jsonl,write_jsonl,write_json
from .workload import compare_levels


def replay(source,root,ledger_file,budget):
    rows=[r for r in read_jsonl(source/"records.jsonl") if r["task"]=="adapt" and passed(r)]
    with exclusive(root):
        ledger=Ledger(ledger_file.resolve(strict=True),budget,digest(str(root.resolve())))
        try:
            client=LiveClient(ledger,provider_config("dashscope-plus"))
            with ThreadPoolExecutor(max_workers=10) as pool:
                votes=list(pool.map(lambda r:compare_levels(client,r),rows))
            report={}
            for name,sets in (("previous",[r["votes"] for r in rows]),("workload",votes)):
                report[name]=dict(total=len(rows),preferred=sum(winners(dict(votes=v))==["chosen","chosen"] for v in sets),
                                  accepted=sum(all(x["winner"]==x["side"] and x["defect"]=="difficulty_mismatch" for x in v) for v in sets))
            write_jsonl(root/"votes.jsonl",[dict(scenario_id=r["scenario_id"],votes=v) for r,v in zip(rows,votes)])
            report["cost"]=sum(a["estimated_spend"] for a in ledger.stats(False))
            write_json(root/"summary.json",report)
            print(report)
        finally:
            ledger.close()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    p.add_argument("root",type=Path)
    p.add_argument("--ledger-file",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    a=p.parse_args()
    replay(a.source,a.root,a.ledger_file,a.budget)
