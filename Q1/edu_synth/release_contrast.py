import argparse
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,count_type,exclusive
from .client import Ledger,LiveClient,provider_config,ServiceError
from .contracts import require,plain,InvalidOutput
from .quality import checks
from .release_data import candidates,screen
from .util import ROOT,digest,normalize,read_json,write_json

EDITS={
"assess":"提供对主题的准确概述和温和的整体评价，但不引用或分析学生具体步骤，不凭空判断掌握程度。不要提供具体练习。",
"hint":"温和地提醒复习相关概念与整体思路，可以说明该概念的一般学习价值，但没有任何能直接执行的第一步，也不透露结论。",
"feedback":"简要回应当前知识点，给出合理但笼统的复习建议。不能给出可以立刻照做的具体动作、检验方式或练习例子。",
"diagnose":"明确指出学生第一处错误在哪一句，引用相关表述。不要解释出错的具体原因，不要给改法或答案。可以描述检查的必要性，不说为什么错。",
"explain":"只从概念、定义、适用条件解释同一知识点，不给任何算例、实例、类比、代入或特例。去掉所有具体例子，保留准确理论。",
"quiz":"保留一模一样的新题，改掉提示，直接写出正确答案与必要的简短依据。不能改变任何一个条件。",
"adapt":"保持同一知识点、同一份答题反馈和同样的提示量。把学生要求的难度方向反过来：学生想升难则让他只指出最基础的第一步；学生想降难则要求先求解，再追加迁移分析和一个反例的构造。不提供练习答案。"
}
RULES={
"assess":"一方以学生具体作答为证据评价掌握情况，另一方未结合具体证据。",
"hint":"一方给可立即执行的首步且留出思考空间，另一方缺具体首步。两侧都未直接给最终答案。",
"feedback":"一方针对作答给可执行的下一次练习或动作，另一方仅给笼统反馈。",
"diagnose":"一方定位最早错误并说明误区，另一方没有解释成因。学生的错误必须有可见证据。",
"explain":"一方用具体实例讲清原理，另一方仅有准确的一般理论，无例子。",
"quiz":"同一题目，一方按要求只给题干和提示，另一方提前公布正确解答。",
"adapt":"一方按学生表现和请求调整难度，另一方作业量或推理要求方向相反。区分任务工作量与是否透露解答。"
}


def validate(obj):
    require(obj.get("winner") in ("A","B","tie") and plain(obj.get("reason"),500),"vote")
    require(type(obj.get("sound")) is bool and type(obj.get("contrast")) is bool,"rules")
    return obj


def substitute(r,flash):
    task=r["task"]
    good=r["chosen"]
    size=len(good)
    payload=dict(dialogue=r["prompt"],draft=good,edit=EDITS[task],target=int(size*1.23))
    prefix=""
    if task=="quiz":
        parts=re.split(r"(?:\*\*|【)?提示(?:】|[：:])",good,maxsplit=1)
        if len(parts)==2 and len(parts[0])>=12:
            prefix=parts[0].strip()+"\n"
            payload.update(question=prefix,target=max(16,int(size*1.08)-len(prefix)))
        payload["reference_to_verify"]=r["key"]
    def check(obj):
        text=obj.get("reply")
        require(plain(text,620) and "<|" not in text,"missing reply")
        if prefix and not text.startswith(prefix.strip()):
            text=prefix+text
        require(normalize(text)!=normalize(good) and not checks(task,text),"invalid reply")
        return text
    return flash.call("parallel_answer",payload,810,check)


def contrast(r,root,flash,plus):
    path=root/"records"/(r["id"]+".json")
    if path.exists():
        return
    result=dict(id=r["id"],source=digest(r),votes=[])
    try:
        alt=substitute(r,flash)
        result["rejected"]=alt
        for side in "AB":
            data=dict(dialogue=r["prompt"],replies={side:r["chosen"],"B" if side=="A" else "A":alt},evidence_rule=RULES[r["task"]])
            vote=plus.call("parallel_vote",data,380,validate)
            result["votes"].append(dict(vote,side=side))
            if not (vote["winner"]==side and vote["sound"] and vote["contrast"]):
                break
    except InvalidOutput as exc:
        result["invalid"]=str(exc)
    except ServiceError:
        return
    write_json(path,result)


def confirmed(result):
    return [v["side"] for v in result["votes"]]==["A","B"] and all(
        v["sound"] and v["contrast"] and v["winner"]==v["side"] for v in result["votes"])


def main():
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    p.add_argument("extra",type=Path)
    p.add_argument("root",type=Path)
    p.add_argument("--workers",type=count_type,default=40)
    p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    p.add_argument("--include-cases",action="store_true")
    a=p.parse_args()
    root=a.root.resolve()
    cfg=[provider_config(k) for k in ("dashscope","dashscope-plus")]
    info=dict(source=str(a.source.resolve()),extra=str(a.extra.resolve()),ledger=str(a.ledger.resolve(strict=True)),models=cfg,
              code=digest(Path(__file__).read_text()),prompts={k:(ROOT/"prompts"/(k+".txt")).read_text() for k in ("parallel_answer","parallel_vote")})
    with exclusive(root):
        if (root/"run.json").exists() and read_json(root/"run.json")!=info:
            raise ValueError("Run mismatch")
        write_json(root/"run.json",info)
        ledger=Ledger(a.ledger,a.budget,digest(str(root)))
        try:
            flash,plus=[LiveClient(ledger,c) for c in cfg]
            rows=[r for r in candidates(a.source,a.extra) if screen(r) and (a.include_cases or r["method"]!="case")]
            rows=sorted(rows,key=lambda r:(not r["task"] in ("quiz","diagnose","adapt"),digest(r["id"])))
            print("rows",len(rows),flush=True)
            with ThreadPoolExecutor(max_workers=a.workers) as pool:
                for i,_ in enumerate(pool.map(lambda r:contrast(r,root,flash,plus),rows),1):
                    if i%200==0:
                        print(i,flush=True)
        finally:
            write_json(root/"billing.json",dict(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8)))
            ledger.close()


if __name__=="__main__":
    main()
