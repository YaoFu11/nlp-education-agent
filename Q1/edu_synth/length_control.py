import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,exclusive
from .client import Ledger,LiveClient,provider_config
from .contracts import InvalidOutput
from .extension import ballot
from .teacher_review import balance,describe
from .util import digest,normalize,read_jsonl,write_json,write_jsonl


def alternative(row,index):
    task=row["task"]
    topic=row["topic"]
    case=row["case"]
    target=len(row["chosen"])
    if task=="explain":
        lead=case["principle"]
        mid=[f"学习{topic}时，关键在于弄清这条规则为什么适用于当前任务，以及它对结果有什么约束。",
             f"理解{topic}的关键在于把握计算对象和规则之间的联系。先理解原理，再记住具体的操作顺序。",
             f"从这个角度看，{topic}的处理过程取决于输入条件和需要得到的输出。理解这层关系有助于把规则用到新的问题中。"]
        end=["","还要留意原有的假设是否成立。","条件变化时，也需要重新检查原先的分析是否适用。","这能帮助你区分表面相似但处理方式不同的任务，减少机械套用规则带来的困惑。"]
    elif task=="assess":
        solved=row["student_evidence"]==case["solution"]
        lead=f"从这道{topic}练习看，"+("你这次的表现不错。" if solved else "你有了初步的思路，还有提升空间。")
        mid=["学习过程中，理解原理和熟练运用都很重要，掌握程度也需要在后续练习中持续观察。",
             "一次练习只能反映当前的部分学习情况，对知识点的理解还要结合不同题目的表现来判断。",
             "对一个知识点的掌握需要逐渐积累，既要熟悉基本概念，也要重视解题时的思路。"]
        end=["","建议继续巩固。","可以在以后的学习中继续关注自己的进步。","后续可以通过更多练习巩固基础，慢慢提高独立分析和解决问题的能力。"]
    elif task=="hint":
        lead=""
        mid=[f"回顾一下{topic}的原理。",f"先想想你学过的{topic}。",f"结合{topic}的基本概念梳理题意。"]
        end=["","再考虑怎样入手。","想想有没有熟悉的思路可以用。","结合以往做过的类似练习，思考哪些已有知识可以帮助你理解题意。"]
    else:
        raise ValueError(task)
    choices=[lead+m+e for m in mid for e in end]
    sign=1 if index%2==0 else -1
    return min(choices,key=lambda s:(sign*(len(s)-target)<=0,abs(len(s)-target)))


def compare(r,client):
    try:
        votes=[]
        for side in "AB":
            replies={side:r["chosen"],"B" if side=="A" else "A":r["rejected"]}
            v=client.call("extension_vote",dict(dialogue=r["prompt"],replies=replies),320,ballot)
            votes.append(dict(v,side=side))
        r["votes"]=votes
        r["accepted"]=all(v["winner"]==v["side"] and v["defect"]==r["defect"] for v in votes)
    except InvalidOutput as exc:
        r["error"]=str(exc)
        r["accepted"]=False
    return r


def control(root,client):
    meta=read_jsonl(root/"reviewed/metadata/preference/train.jsonl")
    ids={m["scenario_id"] for m in meta}
    original=read_jsonl(root/"records.jsonl")
    rows=[r for r in original if r["scenario_id"] in ids]
    if len(rows)!=len(meta) or any(r["split"]!="train" for r in rows):
        raise ValueError("Training mapping mismatch")
    seen={normalize(r[k]) for r in original for k in ("chosen","rejected")}
    edits=[]
    for task in ("explain","assess","hint"):
        candidates=sorted([r for r in rows if r["task"]==task],key=lambda r:digest(r["scenario_id"]))
        for j,r in enumerate(candidates):
            text=alternative(r,j)
            if normalize(text) not in seen:
                seen.add(normalize(text))
                edits.append(dict(r,rejected=text,votes=[]))
    with ThreadPoolExecutor(max_workers=10) as pool:
        reviewed=list(pool.map(lambda r:compare(r,client),edits))
    target=root/"length_control"
    write_jsonl(target/"rechecks.jsonl",reviewed)
    chosen={x["scenario_id"]:x for x in reviewed if x["accepted"]}
    revised=[chosen.get(r["scenario_id"],r) for r in rows]
    keep=balance(revised)
    subset=[r for r in revised if r["scenario_id"] in keep]
    for key,group in (("full",revised),("balanced",subset)):
        write_jsonl(target/key/"preference/train.jsonl",[dict(prompt=r["prompt"],chosen=[dict(role="assistant",content=r["chosen"])],
                    rejected=[dict(role="assistant",content=r["rejected"])]) for r in group])
        write_jsonl(target/key/"metadata/train.jsonl",[dict(row=i,scenario_id=r["scenario_id"],task=r["task"],defect=r["defect"],
                    unit_id=r["unit_id"],split_group=r["split_group"],replaced=r["scenario_id"] in chosen,
                    reason=r["votes"][0]["reason"],evidence=r["votes"]) for i,r in enumerate(group)])
    return dict(before=describe(rows),after=describe(revised),balanced=describe(subset),tested=len(edits),replaced=len(chosen))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--ledger-file",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    a=p.parse_args()
    with exclusive(a.root):
        ledger=Ledger(a.ledger_file.resolve(strict=True),a.budget,digest(str(a.root.resolve()/"length_control")))
        try:
            report=control(a.root,LiveClient(ledger,provider_config("dashscope-plus")))
            report.update(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8),
                          cumulative=round(sum(x["estimated_spend"] for x in ledger.stats()),8))
            write_json(a.root/"length_control/summary.json",report)
            print(report)
        finally:
            ledger.close()
