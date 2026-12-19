import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,count_type,exclusive
from .client import Ledger,LiveClient,provider_config,ServiceError
from .contracts import InvalidOutput,plain,require
from .extension import plan,TASK_MAP,REQUESTS
from .quality import checks
from .util import ROOT,digest,normalize,read_json,read_jsonl,write_json,write_jsonl

GOALS={
    "explain":"学生明确要一个具体例子。用例子演示再说明原理。弱回答只讲理论，不出现实例或特例。",
    "quiz":"学生要求新题和一个提示，先保留答案。两份用完全相同的新题，弱回复改为直接给正确答案。",
    "hint":"学生已有具体题目和卡点，只要下一步提示。给可操作提示，不泄题。弱回答泛泛鼓励复习，不给具体第一步。",
    "diagnose":"学生给有错的分步作答，明确要求第一处错误和成因。弱回答只定位和纠正，不解释原因。",
    "feedback":"学生提交具体尝试，要一条可以马上照做的改进动作。弱回答只泛泛点评，无可操作动作。",
    "assess":"学生请依据具体答题证据判断掌握情况和局限。弱回答给宽泛评价，不引用作答证据。",
    "adapt":"给出学生作答依据，成功后请求更难或失败后请求更简单的练习，不公布答案。两份都给可解的新题，要求的推理量相反，一侧只要求列出首步，一侧要求推导并分析反例。"
}
ANGLES=["课堂笔记中的一个疑惑","辨析两个易混概念","调试一个微型实验","解释边界情况","比较改变一个条件前后的结果","反驳一个常见误解","把结论应用到中文文本","用很小的输入手算或跟踪流程","分析模型行为的原因","从一个反例切入","核查一段算法描述","联系另一门基础课","一次复习自测","检验一种简化假设","课堂讨论中的争议","将课本思路迁移到新语料"]


def jobs(units,rounds,seed):
    result=[]
    groups={}
    lookup={u["unit_id"]:u for u in units}
    for j,u in enumerate(units):
        if groups.setdefault(u["split_group"],u["split"])!=u["split"]:
            raise ValueError("Split conflict")
        for k in range(rounds):
            if u["split"]!="train" and k>=10 and k<16:
                continue
            task=list(GOALS)[(k+j)%7]
            level=["基础","中级","中级","高级","基础"][(k*3+j)%5]
            multi=(k+2*j)%5<2
            data=dict(topic=u["knowledge_point"],source=u["content"],task=task,goal=GOALS[task],
                      defect=TASK_MAP[task][0],level=level,multi=multi,angle=ANGLES[(3*j+k)%len(ANGLES)],
                      brevity="优选略短" if (j+k//7)%2 else "优选略长",
                      focus=u["learning_objectives"][k%len(u["learning_objectives"])])
            req=REQUESTS.get(task,("根据我的解法，请出一道更难的迁移题，不要给答案。" if (j+k//7)%2 else "根据我这次的错误，能出一道更简单、有步骤提示的练习吗？请保留答案。"))
            data["z_mandatory"]=dict(user_must_end_with=req,teacher_goal=GOALS[task],earlier_turns=multi)
            result.append((u,data,None))
    for x in plan(units,seed,True,24):
        result.append((lookup[x["unit_id"]],dict(task=x["task"],multi=bool(x["history"]),level="基础" if x["task"] in ("quiz","hint") else "中级"),x))
    return sorted(result,key=lambda a:digest([a[0]["unit_id"],a[1],seed]))


def scene(obj,data):
    keys=["user","good","weak","key"]+(["u0","a0"] if data["multi"] else [])
    for k in keys:
        require(plain(obj.get(k),650) and "<|" not in obj[k] and "⟦" not in obj[k],k)
    require(data["z_mandatory"]["user_must_end_with"] in obj["user"],"missing user goal")
    require(len(obj["user"])>len(data["z_mandatory"]["user_must_end_with"])+5 or data["multi"],"missing context")
    require(normalize(obj["good"])!=normalize(obj["weak"]),"duplicate")
    require(not checks(data["task"],obj["good"]),"visible quality")
    return {k:obj[k].strip() for k in keys}


def judge(obj):
    require(all(type(obj.get(k)) is bool for k in ("context","facts_A","facts_B","meets_A","meets_B")),"boolean")
    require(obj.get("winner") in ("A","B","tie") and plain(obj.get("reason"),420) and plain(obj.get("defect"),60),"vote")
    return obj


def prepare(u,d,x,flash):
    if x:
        return x["history"]+[dict(role="user",content=x["prefix"]+"\n"+x["original"])],x["chosen"],x["rejected"],x["case"]["solution"]
    obj=flash.call("release_scene",d,1300,lambda o:scene(o,d))
    prompt=[]
    if d["multi"]:
        prompt=[dict(role="user",content=obj["u0"]),dict(role="assistant",content=obj["a0"])]
    prompt.append(dict(role="user",content=obj["user"]))
    return prompt,obj["good"],obj["weak"],obj["key"]


def produce(root,job,flash,plus):
    u,d,x=job
    sid="nlp_"+digest([u["unit_id"],d,x])[:22]
    path=root/"records"/(sid+".json")
    if path.exists():
        return read_json(path)
    row=dict(id=sid,unit_id=u["unit_id"],split=u["split"],split_group=u["split_group"],task=d["task"],
             multi=d["multi"],level=d["level"],method="verified_template" if x else "grounded",votes=[])
    try:
        prompt,good,weak,key=prepare(u,d,x,flash)
        row.update(prompt=prompt,chosen=good,rejected=weak,key=key)
        for side in ("AB" if int(sid[-1],16)%2 else "BA"):
            alternatives={side:good,"A" if side=="B" else "B":weak}
            payload=dict(task=d["task"],source=u["content"],dialogue=prompt,answers=alternatives,student_request=prompt[-1]["content"])
            vote=plus.call("release_judge",payload,380,judge)
            row["votes"].append(dict(vote,side=side))
            if not vote["context"] or not vote["facts_"+side] or not vote["meets_"+side]:
                break
    except InvalidOutput as exc:
        row["invalid"]=str(exc)
    except ServiceError as exc:
        row["network"]=str(exc)
        return row
    write_json(path,row)
    return row


def usable(row):
    votes=row["votes"]
    return sorted(v["side"] for v in votes)==["A","B"] and all(
        v["context"] and v["facts_"+v["side"]] and v["meets_"+v["side"]] for v in votes)


def pair(row):
    return usable(row) and all(v["winner"]==v["side"] and v["facts_A"] and v["facts_B"]
        and v["defect"]==TASK_MAP[row["task"]][0] for v in row["votes"])


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    p.add_argument("--workers",type=count_type,default=32)
    p.add_argument("--rounds",type=count_type,default=16)
    p.add_argument("--limit",type=count_type)
    a=p.parse_args()
    units=read_jsonl(a.knowledge)
    tasks=jobs(units,a.rounds,2711)
    if a.limit:
        tasks=tasks[:a.limit]
    root=a.root.resolve()
    configs=[provider_config(k) for k in ("dashscope","dashscope-plus")]
    snapshot=dict(knowledge=digest(units),models=configs,ledger=str(a.ledger.resolve(strict=True)),seed=2711,
                  code=digest(Path(__file__).read_text()),prompts={n:(ROOT/"prompts"/(n+".txt")).read_text()
                  for n in ("release_scene","release_judge")})
    with exclusive(root):
        if (root/"run.json").exists() and read_json(root/"run.json")!=snapshot:
            raise ValueError("Configuration changed")
        write_json(root/"run.json",snapshot)
        ledger=Ledger(a.ledger,a.budget,digest(str(root)))
        try:
            flash,plus=[LiveClient(ledger,c) for c in configs]
            print("planned",len(tasks),flush=True)
            with ThreadPoolExecutor(max_workers=a.workers) as pool:
                totals=Counter()
                for i,row in enumerate(pool.map(lambda t:produce(root,t,flash,plus),tasks),1):
                    totals[row["split"]+"_sft"]+=int(usable(row))
                    totals[row["split"]+"_pair"]+=int(pair(row))
                    totals["network"]+=int("network" in row)
                    if i%100==0 or i==len(tasks):
                        print(i,dict(totals),flush=True)
        finally:
            billing=dict(run=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8),
                         cumulative=round(sum(x["estimated_spend"] for x in ledger.stats()),8))
            write_json(root/"billing.json",billing)
            print(billing)
            ledger.close()


if __name__=="__main__":
    main()
