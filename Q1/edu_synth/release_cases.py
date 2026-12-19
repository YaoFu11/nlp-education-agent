import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,count_type,exclusive
from .client import Ledger,LiveClient,provider_config,ServiceError
from .contracts import plain,require,InvalidOutput
from .extension import TASK_MAP,ROUTES
from .quality import checks
from .release import ANGLES
from .util import ROOT,digest,read_json,read_jsonl,write_json
from .workload import compare_levels

FIELDS=("question","solution","hint","attempt","cause","action","theory","prior")
NEED=dict(quiz=["solution","hint"],diagnose=["attempt","cause"],adapt=["prior","hint","solution"],
          assess=["attempt","cause"],hint=["hint","solution"],feedback=["attempt","action"],explain=["solution","theory"])
ORDER=("diagnose","quiz","adapt","assess","hint","feedback","explain","diagnose","adapt","quiz")


def case_check(obj):
    require(all(plain(obj.get(k),350) and "<|" not in obj[k] for k in FIELDS),"invalid fields")
    return {k:obj[k].strip() for k in FIELDS}


def valid(obj):
    require(all(type(obj.get(k)) is bool for k in FIELDS) and plain(obj.get("reason"),500),"invalid review")
    return obj


def rating(obj):
    require(obj.get("winner") in ("A","B","tie") and type(obj.get("both_sound")) is bool and plain(obj.get("defect"),60) and plain(obj.get("reason"),500),"invalid vote")
    return obj


def render(c,topic,t,n):
    q=c["question"]
    s=c["solution"]
    h=c["hint"]
    prior=c["prior"]
    work=c["attempt"]
    cause=c["cause"]
    turns=[]
    if t=="explain":
        user=f"我刚接触{topic}。能不能结合一道具体题目，把原理和解法一起讲清楚？"
        good=c["theory"]+"\n"+q+"\n"+s
        bad=c["theory"]+"学习这个知识点时，除了理解基本定义，还要注意它的适用范围。只有弄清题目给出的条件和解题目标，才能决定如何运用这个原理。"
    elif t=="quiz":
        user=[f"请给我一道关于{topic}的自测题。题后留个切入点就好，别给结论。",
              f"想检验一下我对{topic}的理解。能出题并附一条提示吗？先不看答案。"][n%2]
        good=q+"\n提示："+h
        bad=q+"\n解答："+s
    elif t=="adapt":
        user=f"我对{topic}的理解是：{prior}想增加一点难度。请布置一道需要多步分析的新题，别直接解答。"
        good=q+"请先给出推导依据，再改变一个条件，判断原结论是否仍然成立并说明理由。"
        bad=q+"这次先不求完整结论，只列出题目中已知的条件，把第一步需要用到的概念写出来即可。"
    elif t=="hint":
        user=q+"这道题我不知道怎么入手。只给一个具体的起步提示，让我自己继续。"
        good=h
        bad=f"试着回想一下{topic}的核心知识，再仔细审题。"
    else:
        turns=[dict(role="user",content=f"我想练习{topic}，请先出题，等我作答。"),dict(role="assistant",content=q)]
        if t=="diagnose":
            user=work+"\n我这一步推断哪里不对？请具体解释背后的误解，先不写完整解答。"
            good=cause
            bad=f"你对{topic}的这一步推断有问题，暂时不要沿用这个结论。可以重新整理一下刚才的逻辑，再判断该怎么改。"
        elif t=="assess":
            user=work+"\n就这一段作答而言，哪一点还没掌握？请结合我写的内容说明。"
            good="从这次推断看，还有一个概念需要厘清。"+cause
            bad=f"从你对{topic}的回答来看，你已经尝试运用课堂上的知识，但对其中的细节还没有完全掌握。后续可以再多做练习，逐步熟悉这个知识点。"
        else:
            user=work+"\n针对我现在的问题，接下来我能做什么具体练习来纠正？"
            good=c["action"]
            bad=f"建议再巩固一下{topic}的相关基础。保持练习习惯，注意把课堂上的知识和实际问题联系起来。"
    return turns+[dict(role="user",content=user)],good,bad


def build(root,unit,j,k,flash,plus):
    task=ORDER[k%len(ORDER)]
    name=unit["knowledge_point"]
    topic=ROUTES[name]["topic"] or name
    payload=dict(topic=name,source=unit["content"],angle=ANGLES[(j+k*3)%len(ANGLES)],focus=unit["learning_objectives"][k%len(unit["learning_objectives"])],task=task)
    sid="case_"+digest([unit["unit_id"],payload,k])[:22]
    path=root/"records"/(sid+".json")
    if path.exists():
        return
    r=dict(id=sid,unit_id=unit["unit_id"],split=unit["split"],split_group=unit["split_group"],
           task=task,level="高级" if task=="adapt" else "中级",method="case",votes=[])
    try:
        c=flash.call("case_builder",payload,980,case_check)
        r["case"]=c
        check=plus.call("case_review",dict(source=unit["content"],case=c),400,valid)
        r["check"]=check
        if all(check[f] for f in ["question"]+NEED[task]):
            prompt,good,bad=render(c,topic,task,j+k)
            require(not checks(task,good) and not checks(task,bad),"quality")
            r.update(prompt=prompt,chosen=good,rejected=bad,key=c["solution"],multi=len(prompt)>1)
            if task=="adapt":
                r["direction"]="up"
                r["votes"]=compare_levels(plus,r)
            else:
                for side in "AB":
                    replies={side:good,"B" if side=="A" else "A":bad}
                    v=plus.call("case_vote",dict(dialogue=prompt,replies=replies),310,rating)
                    r["votes"].append(dict(v,side=side))
    except InvalidOutput as exc:
        r["invalid"]=str(exc)
    except ServiceError:
        return
    write_json(path,r)


def approved(row):
    return len(row["votes"])==2 and all(v["winner"]==v["side"] and v.get("both_sound",True)
        and v["defect"]==TASK_MAP[row["task"]][0] for v in row["votes"])


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    p.add_argument("--workers",type=count_type,default=32)
    p.add_argument("--rounds",type=count_type,default=7)
    a=p.parse_args()
    units=read_jsonl(a.knowledge)
    root=a.root.resolve()
    cfg=[provider_config(k) for k in ("dashscope","dashscope-plus")]
    info=dict(code=digest(Path(__file__).read_text()),knowledge=digest(units),models=cfg,ledger=str(a.ledger.resolve(strict=True)),
              prompts={n:(ROOT/"prompts"/(n+".txt")).read_text() for n in ("case_builder","case_review","case_vote","workload")})
    with exclusive(root):
        if (root/"run.json").exists() and read_json(root/"run.json")!=info:
            raise ValueError("Run changed")
        write_json(root/"run.json",info)
        ledger=Ledger(a.ledger,a.budget,digest(str(root)))
        try:
            flash,plus=[LiveClient(ledger,c) for c in cfg]
            jobs=[(u,j,k) for k in range(a.rounds) for j,u in enumerate(units)]
            with ThreadPoolExecutor(max_workers=a.workers) as pool:
                for i,_ in enumerate(pool.map(lambda args:build(root,*args,flash,plus),jobs),1):
                    if i%100==0:
                        print(i,flush=True)
        finally:
            write_json(root/"billing.json",dict(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8)))
            ledger.close()


if __name__=="__main__":
    main()
