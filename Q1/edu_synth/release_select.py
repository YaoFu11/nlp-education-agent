import argparse
from collections import Counter,defaultdict
from pathlib import Path
import re
import numpy as np
from scipy.optimize import LinearConstraint,Bounds,milp
from scipy.sparse import coo_matrix
from .extension import TASK_MAP
from .quality import checks
from .release_contrast import confirmed,RULES
from .release_data import ARTIFACTS,load,tokenizer,tokens
from .util import digest,grams,normalize,read_json,read_jsonl,write_json,write_jsonl

TARGETS={"train":(1000,500),"validation":(125,62),"test":(125,63)}
BAD=re.compile(r'根据(?:上述|上面的|给定的)?(?:截图|图中|图示)|请看下图|如图[中示]|上面的图|TODO|PLACEHOLDER|<think>|[？。][，。]|必然导致梯度|消除了梯度消失|保证不会过拟合|总是优于|一定优于|完全避免了梯度|彻底解决了梯度|你已经完全掌握|ASCII.{0,8}256|每个时间步对应的词向量分布|打印隐藏层状态，对比|中心词向量分布特征')


def bad(text):
    return bool(BAD.search(text) or text.count(chr(96)*3)%2 or text.count("$")%2)


def near(rows):
    postings=defaultdict(list)
    sets=[]
    pairs=set()
    for i,r in enumerate(rows):
        text="".join(m["content"] for m in r["prompt"])+r["chosen"]
        g=grams(re.sub(r"[0-9]+","数",text))
        counts=Counter(j for a in g for j in postings[a])
        for j,n in counts.items():
            if n>=.80*(len(g)+len(sets[j])-n):
                pairs.add((j,i))
        for a in g:
            postings[a].append(i)
        sets.append(g)
    return pairs


def prepare(main,cases,contrast,t,exclude):
    rows=load(main,cases,t)
    eligible=[]
    for r in rows:
        if r["id"] in exclude or bad(r["chosen"]) or any(bad(x["content"]) for x in r["prompt"]):
            continue
        if r["task"] in ("adapt","quiz","hint") and re.search(r"(?:答案|解析|解答|正确选项)\s*[：:]|答案为|答案是|正确答案应为",r["chosen"]):
            continue
        if r["task"]=="assess" and re.search("说明你.*(不|没)|未提及|未解释|未能说明|未展示|未涉及|缺乏对",r["chosen"]):
            continue
        if r["task"]=="adapt" and not re.search("题|尝试|试试|练习|假设|设有|分析|推导|给定|请|设计|考虑",r["chosen"]):
            continue
        variants=[]
        if r["pair"]:
            variants.append(dict(rejected=r["rejected"],votes=r["votes"],mode="initial"))
        f=contrast/"records"/(r["id"]+".json")
        if f.exists():
            alt=read_json(f)
            base={k:v for k,v in r.items() if k not in ("a","b","gap","length","sft_length")}
            if digest(base)!=alt["source"]:
                base["pair"]=True
                if digest(base)!=alt["source"]:
                    raise ValueError("Changed contrast source")
            if confirmed(alt):
                variants.append(dict(rejected=alt["rejected"],votes=alt["votes"],mode="parallel"))
        r["variants"]=[]
        for v in variants:
            weak=v["rejected"]
            if bad(weak) or ARTIFACTS.search(weak) or checks(r["task"],weak) or normalize(weak)==normalize(r["chosen"]):
                continue
            v.update(tokens(dict(r,rejected=weak),t))
            if v["length"]<=1024 and v["gap"]<=.5 and v["b"]>=10:
                r["variants"].append(v)
        eligible.append(r)
    return eligible


def solve(rows,split,goals):
    s,p=goals
    n=len(rows)
    variants=[(i,v) for i,r in enumerate(rows) for v in r["variants"]]
    size=n+len(variants)
    scores=[]
    for r in rows:
        score=0.3 if r["method"]=="verified_template" else .1 if r["method"]=="grounded" else 0
        score+=min(70,r["a"])*.002
        if re.search('你的观察很|直觉很|你的理解非常|教材中|教材指出|根据(?:题意|教材)',r["chosen"]):
            score-=.12
        scores.append(-score)
    scores.extend(v["gap"]*3+2*(v["gap"]>.2) for i,v in variants)
    coords=[]
    lows=[]
    highs=[]
    def add(entries,low,high):
        coords.extend((len(lows),i,w) for i,w in entries)
        lows.append(low)
        highs.append(high)
    def count(ids,low,high):
        add(((i,1) for i in ids),low,high)
    covered=defaultdict(list)
    texts=defaultdict(list)
    prompts=defaultdict(list)
    for i,r in enumerate(rows):
        texts[normalize(r["chosen"])].append(i)
        prompts[digest(r["prompt"])].append(i)
    for j,(i,v) in enumerate(variants,n):
        covered[i].append(j)
        texts[normalize(v["rejected"])].append(j)
    for i,js in covered.items():
        add([(j,1) for j in js]+[(i,-1)],-1,0)
    for ids in [*texts.values(),*prompts.values()]:
        if len(ids)>1:
            count(ids,0,1)
    for i,j in near(rows):
        count([i,j],0,1)
    count(range(n),s,s)
    count(range(n,size),p,p)
    train=split=="train"
    for flag,targ in [(True,s),(False,p)]:
        items=[(i,r,None) for i,r in enumerate(rows)] if flag else [(j,rows[i],v) for j,(i,v) in enumerate(variants,n)]
        multi=round(targ*.4)
        count([j for j,r,v in items if r["multi"]],multi,multi)
        for task in TASK_MAP:
            group=[(j,v) for j,r,v in items if r["task"]==task]
            lower=int(targ*((.095 if flag else .06) if train else .04))
            upper=round(targ*(.19 if train else .28))
            count([j for j,v in group],min(lower,len(group)),upper)
            if not flag:
                margin=10 if train else 20
                add([(j,int(v["a"]>v["b"])-int(v["a"]<v["b"])) for j,v in group],-margin,margin)
        for uid in sorted({r["unit_id"] for r in rows}):
            group=[j for j,r,v in items if r["unit_id"]==uid]
            count(group,min(len(group),3 if flag else 1),17 if flag else 10)
    if train:
        add([(j,int(v["a"]>v["b"])-int(v["a"]<v["b"])) for j,(i,v) in enumerate(variants,n)],-2,2)
    y,x,z=zip(*coords)
    mat=coo_matrix((z,(y,x)),shape=(len(lows),size)).tocsc()
    result=milp(scores,integrality=np.ones(size),bounds=Bounds(0,1),constraints=LinearConstraint(mat,lows,highs),
                options=dict(time_limit=55,mip_rel_gap=.002))
    if result.x is None:
        raise ValueError((split,n,len(variants),result.message))
    bits=np.rint(result.x).astype(int)
    if not (np.all(mat@bits>=lows) and np.all(mat@bits<=highs)):
        raise ValueError("Constraint failure")
    selected={i:v for j,(i,v) in enumerate(variants,n) if bits[j]}
    return [(r,selected.get(i)) for i,r in enumerate(rows) if bits[i]]


def export(root,rows,units,targets):
    used=set()
    seen=set()
    sources={}
    stats={}
    for split,goals in targets.items():
        taken=solve([r for r in rows if r["split"]==split],split,goals)
        data=defaultdict(list)
        meta=defaultdict(list)
        for r,v in sorted(taken,key=lambda x:digest(x[0]["id"])):
            unit=units[r["unit_id"]]
            if unit["split"]!=split or unit["split_group"]!=r["split_group"] or digest(r["prompt"]) in used:
                raise ValueError("Conflicting split or prompt")
            used.add(digest(r["prompt"]))
            sources[r["unit_id"]]=unit
            m={k:r[k] for k in ("id","unit_id","split_group","task","level","multi","method")}
            m.update(topic=unit["knowledge_point"],source_id=unit["source"]["id"],tokens=r["sft_length"])
            pos=dict(role="assistant",content=r["chosen"])
            meta["sft"].append(dict(m,row=len(data["sft"])))
            data["sft"].append(dict(messages=r["prompt"]+[pos]))
            if v:
                meta["preference"].append(dict(m,row=len(data["preference"]),tokens=v["length"],chosen_tokens=v["a"],rejected_tokens=v["b"],gap=v["gap"],defect=TASK_MAP[r["task"]][0],criterion=RULES[r["task"]],review=v["votes"],mode=v["mode"]))
                data["preference"].append(dict(prompt=r["prompt"],chosen=[pos],rejected=[dict(role="assistant",content=v["rejected"])]))
            for text in ([r["chosen"],v["rejected"]] if v else [r["chosen"]]):
                if normalize(text) in seen:
                    raise ValueError("Duplicate answer "+r["id"])
                seen.add(normalize(text))
        stats[split]={}
        for k in ("sft","preference"):
            ms=meta[k]
            report=dict(count=len(ms),topics=len({m["unit_id"] for m in ms}),multiturn=sum(m["multi"] for m in ms),tasks=dict(Counter(m["task"] for m in ms)),methods=dict(Counter(m["method"] for m in ms)),max_tokens=max(m["tokens"] for m in ms))
            if k=="preference":
                report.update(near=sum(m["gap"]<=.2 for m in ms),max_gap=max(m["gap"] for m in ms),longer=sum(m["chosen_tokens"]>m["rejected_tokens"] for m in ms),shorter=sum(m["chosen_tokens"]<m["rejected_tokens"] for m in ms))
            stats[split][k]=report
            write_jsonl(root/k/(split+".jsonl"),data[k])
            write_jsonl(root/"metadata"/k/(split+".jsonl"),ms)
    write_jsonl(root/"sources.jsonl",[{k:u[k] for k in ("unit_id","knowledge_point","source","source_line_range","source_sha256","split","split_group")} for u in sources.values()])
    write_json(root/"summary.json",stats)
    return stats


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name,default in dict(main="runs/formal-02",cases="runs/formal-cases",contrast="runs/formal-contrast",knowledge="runs/live/knowledge_units.jsonl",output="dataset",tokenizer=None,exclude=None).items():
        parser.add_argument("--"+name,type=Path,default=default)
    a=parser.parse_args()
    rows=prepare(a.main,a.cases,a.contrast,tokenizer(a.tokenizer),read_json(a.exclude) if a.exclude else {})
    export(a.output,rows,{u["unit_id"]:u for u in read_jsonl(a.knowledge)},TARGETS)
