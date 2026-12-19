import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from random import Random

from .__main__ import budget_type, exclusive
from .client import Ledger, LiveClient, provider_config
from .contracts import InvalidOutput, require, plain
from .expanded_cases import exercise
from .quality import checks
from .structured import TASKS
from .util import ROOT, digest, normalize, read_json, read_jsonl, write_json, write_jsonl

ROUTES=read_json(ROOT/"config/topic_routes.json")
TASK_MAP={**TASKS,"assess":("generic_feedback","评价缺少学生作答证据。"),"adapt":("difficulty_mismatch","下一题与请求的难度方向相反。")}
REQUESTS={
    "explain":"请讲清原理，并给一个完整的小算例。",
    "quiz":"请出一道练习，给一个提示，先别公布答案。",
    "hint":"只提示我具体从哪一步开始，不要给最终答案。",
    "diagnose":"请定位我第一处错误并解释原因，先别给完整答案。",
    "feedback":"请根据我的做法给一条能立刻执行的练习建议。",
    "assess":"请结合我写的步骤，评价我已经掌握什么，还有什么没有掌握。"
}


def compose(topic,task,c,next_case,up,single):
    request=REQUESTS.get(task,"请根据我的作答，给一道更难的新题，先不要解答。" if up else "请根据我的作答，给一道更简单、有步骤提示的新题，先不要解答。")
    history=[]
    prefix=""
    evidence=None
    if task=="explain":
        prefix=f"我在复习{topic}。"
        good=c.principle+"\n"+c.stem+"\n"+c.solution
        bad=c.principle+f"把握这一点有助于理解{topic}，也能为后面的相关练习打好基础。"
    elif task=="quiz":
        prefix=f"我想自测一下{topic}。"
        good=c.stem+"\n提示："+c.hint
        bad=c.stem+"\n"+c.solution
    elif task=="hint":
        prefix=c.stem
        good=c.hint
        bad=f"请先复习{topic}的相关定义，读清条件，再想想可以怎样利用它们。"
    else:
        solved=task in ("assess","adapt") and up
        evidence=c.solution if solved else f"第一步，{c.correct_step}。第二步，{c.wrong_step}。"
        if single:
            prefix=f"我在做这道题：{c.stem}我的作答是：{evidence}"
        else:
            history=[dict(role="user",content=f"我学过{topic}的定义，请出一道练习。"),dict(role="assistant",content=c.stem)]
            prefix=evidence
        if task=="diagnose":
            lead=f"第一步正确。最早的错误是第二步的“{c.wrong_step}”。"
            good=lead+c.cause
            bad=lead+"这一步还需要仔细检查，请再想想当时是怎么做的。"
        elif task=="feedback":
            lead=f"“{c.correct_step}”判断正确，第二步需要调整。"
            good=lead+c.action
            bad=lead+f"建议再巩固一下{topic}的相关知识，争取逐渐提高准确性。"
        elif task=="assess":
            if solved:
                good=f"你在这道题中正确运用了{topic}，写出的结果 {c.answer} 正确。依据是：{c.solution}这次作答没有明显错误，换一种条件能否独立完成还需验证。"
                bad=f"这道{topic}练习完成得不错，继续保持学习节奏。"
            else:
                good=f"从“{c.correct_step}”看，第一步已掌握。第二步“{c.wrong_step}”暴露了理解上的缺口。{c.cause}"
                bad=f"在{topic}上你有了一定基础，不过还有提升空间。后续可以继续复习。"
        else:
            lead=f"你这次得到了正确结果 {c.answer}，可以试试进阶题。" if solved else f"你在“{c.wrong_step}”这里卡住了，我们先把任务拆小。"
            easy=next_case.stem+"先不用算完，只写出第一步。提示："+next_case.hint
            hard=next_case.stem+"请给出完整推导，再构造一个常见错误并说明它会怎样影响结果。"
            good,bad=(lead+hard,lead+easy) if solved else (lead+easy,lead+hard)
    return history,prefix,request,good,bad,evidence


def plan(units,seed,controlled=False,offset=0):
    rng=Random(seed)
    records=[]
    groups={}
    mapping={u["knowledge_point"]:u for u in units}
    if len(mapping)!=len(units) or set(mapping)!=set(ROUTES):
        raise ValueError("Knowledge manifest mismatch")
    for name,route in ROUTES.items():
        topic=route["topic"]
        if not topic:
            continue
        unit=mapping[name]
        if groups.setdefault(unit["split_group"],unit["split"])!=unit["split"]:
            raise ValueError("Split conflict")
        numbers=rng.sample(range(2+offset,14+offset),8)
        for j,task in enumerate(TASK_MAP):
            index=len(records)//7
            up=(index+j)%2==0
            single=task=="feedback" or (task=="assess" and index%5==0)
            n=numbers[j]
            c=exercise(topic,n)
            nxt=exercise(topic,numbers[-1])
            hist,prefix,req,good,bad,evidence=compose(topic,task,c,nxt,up,single)
            if controlled and task=="adapt":
                lead=f"这次的结果 {c.answer} 正确。" if up else f"第二步“{c.wrong_step}”需要再检查。"
                shared=lead+nxt.stem+("提示："+nxt.hint if not up else "")
                easy=shared+"这次只需列出第一步，不用算出最终结果。"
                hard=shared+"这次请写出全部推导，再构造一种错误解法并解释其后果。"
                good,bad=(hard,easy) if up else (easy,hard)
            if checks(task,good) or checks(task,bad) or normalize(good)==normalize(bad):
                raise ValueError((topic,task,checks(task,good),checks(task,bad)))
            rows=dict(topic=topic,task=task,n=n,case=asdict(c),history=hist,prefix=prefix,original=req,
                      chosen=good,rejected=bad,defect=TASK_MAP[task][0],student_evidence=evidence,
                      scenario_id="scene_"+digest([unit["unit_id"],task,n,prefix,req,seed])[:20],
                      next_case=asdict(nxt) if task=="adapt" else None,
                      direction=("up" if up else "down") if task=="adapt" else None,
                      **{k:unit[k] for k in ("unit_id","split","split_group","source_sha256")})
            records.append(rows)
    return records


def validation(obj):
    require(all(type(obj.get(k)) is bool for k in ("equivalent","correct","follows")) and plain(obj.get("reason"),500),"review")
    return obj


def ballot(obj):
    require(obj.get("winner") in ("A","B","tie") and obj.get("defect") in {v[0] for v in TASK_MAP.values()}|{"none","other"},"vote")
    require(plain(obj.get("reason"),500) and ((obj["winner"]=="tie")== (obj["defect"]=="none")),"vote reason")
    return obj


def process(r,flash,plus):
    def style(obj):
        s=obj.get("request")
        require(plain(s,120) and not any(k.isdigit() for k in s.replace(r["topic"],"")),"invalid request")
        return s.strip()

    try:
        req=flash.call("request_style",dict(topic=r["topic"],request=r["original"]),160,style)
        r["prompt"]=r["history"]+[dict(role="user",content=r["prefix"]+"\n"+req)]
        r["rewritten"]=normalize(req)!=normalize(r["original"])
        review=plus.call("extension_check",dict(original=r["original"],dialogue=r["prompt"],candidate=r["chosen"]),320,validation)
        r["review"]=review
        if not all(review[k] for k in ("equivalent","correct","follows")):
            return
        r["votes"]=[]
        for side in "AB":
            replies={side:r["chosen"],"B" if side=="A" else "A":r["rejected"]}
            v=plus.call("extension_vote",dict(dialogue=r["prompt"],replies=replies),320,ballot)
            mapped="tie" if v["winner"]=="tie" else "chosen" if v["winner"]==side else "rejected"
            r["votes"].append(dict(v,side=side,mapped=mapped))
    except InvalidOutput as exc:
        r["error"]=str(exc)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--run-dir",type=Path,required=True)
    p.add_argument("--ledger-file",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    p.add_argument("--seed",type=int,default=2401)
    p.add_argument("--controlled",action="store_true")
    args=p.parse_args()
    root=args.run_dir.resolve()
    units=read_jsonl(args.knowledge)
    records=plan(units,args.seed,args.controlled)
    with exclusive(root):
        snapshot=dict(seed=args.seed,controlled=args.controlled,plans=digest(records),providers=[provider_config(k) for k in ("dashscope","dashscope-plus")],
                      ledger=str(args.ledger_file.resolve()),prompts={k:(ROOT/"prompts"/(k+".txt")).read_text() for k in ("request_style","extension_check","extension_vote")})
        if (root/"run.json").exists() and read_json(root/"run.json")!=snapshot:
            raise ValueError("Choose a fresh run")
        write_json(root/"run.json",snapshot)
        write_jsonl(root/"routes.jsonl",[dict(name=u["knowledge_point"],unit_id=u["unit_id"],split=u["split"],source=u["source"],**ROUTES[u["knowledge_point"]]) for u in units])
        ledger=Ledger(args.ledger_file.resolve(strict=True),args.budget,digest(str(root)))
        try:
            flash,plus=[LiveClient(ledger,c) for c in snapshot["providers"]]
            def one(r):
                f=root/"records"/(r["scenario_id"]+".json")
                if not f.exists():
                    process(r,flash,plus)
                    write_json(f,r)
                return read_json(f)
            with ThreadPoolExecutor(max_workers=12) as pool:
                results=list(pool.map(one,records))
            write_jsonl(root/"records.jsonl",results)
        finally:
            stats=dict(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8),cumulative=round(sum(x["estimated_spend"] for x in ledger.stats()),8))
            write_json(root/"billing.json",stats)
            print(stats)
            ledger.close()


if __name__=="__main__":
    main()
