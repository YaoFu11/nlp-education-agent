from collections import Counter
from pathlib import Path
import re

from .quality import checks
from .release import pair,usable
from .release_cases import approved
from .util import read_json,read_jsonl,digest,normalize

TEMPLATE="You are a helpful assistant."
ARTIFACTS=re.compile(r"占位符|供学生|弱回答|教材片段|根据所给|用户要求|请教师|学生可见|题干省略|见下图|如图所示|上述图片|上图所示|PLACEHOLDER|<\||[？。][，。]|\\begin\{document\}|\[MASK\]\s*\[MASK\]\s*\[MASK\]\s*\[MASK\]")


def tokenizer(path=None):
    from tokenizers import Tokenizer
    if path is None:
        path=next(Path.home().glob(".cache/huggingface/hub/models--Qwen--Qwen2.5-0.5B/snapshots/*/tokenizer.json"))
    return Tokenizer.from_file(str(path))


def chat(messages):
    turns=messages if messages[0]["role"]=="system" else [dict(role="system",content=TEMPLATE)]+messages
    return "".join("<|im_start|>"+m["role"]+"\n"+m["content"]+"<|im_end|>\n" for m in turns)


def candidates(main,extra):
    for f in sorted((main/"fact/records").glob("nlp_*.json")):
        audit=read_json(f)
        if not audit["sft"]:
            continue
        r=read_json(main/"records"/f.name)
        if digest(r)!=audit["input"] or not usable(r):
            raise ValueError("Stale factual audit")
        r.update(pair=pair(r) and audit["pair"],fact=audit["review"]["evidence"])
        yield r
    for f in sorted((extra/"records").glob("case_*.json")):
        r=read_json(f)
        if approved(r):
            r.update(pair=True,fact=r["check"]["reason"])
            yield r


def tokens(r,t):
    a,b=[len(t.encode(r[k],add_special_tokens=False).ids) for k in ("chosen","rejected")]
    full=[len(t.encode(chat(r["prompt"]+[dict(role="assistant",content=r[k])]),add_special_tokens=False).ids) for k in ("chosen","rejected")]
    return dict(a=a,b=b,gap=round(abs(a-b)/max(a,b,1),6),length=max(full),sft_length=full[0])


def screen(r):
    texts=[m["content"] for m in r["prompt"]]+[r["chosen"]]
    if any(ARTIFACTS.search(s) for s in texts) or any(checks(r["task"],s) for s in texts[1:-1:2]+[r["chosen"]]):
        return False
    if len(normalize(r["chosen"]))<10 or len(normalize(texts[-2]))<13:
        return False
    if r["task"] in ("assess","feedback") and re.search("未提及.{0,24}(?:不理解|薄弱|不足|尚未掌握|欠缺)|没(?:写|有提).{0,22}(?:说明你|这表明)|掌握了全部|说明你还没有",r["chosen"]):
        return False
    if r["task"] in ("hint","quiz","adapt") and re.search("最终答案[是为：:]|标准答案[是为：:]|参考答案[是为：:]|答案如下|正确答案[是为：:]",r["chosen"]):
        return False
    return True


def load(main,extra,t):
    rows=[]
    for r in candidates(main,extra):
        if not screen(r):
            continue
        r.update(tokens(r,t))
        if r["sft_length"]>1024:
            continue
        if r["pair"] and (r["length"]>1024 or ARTIFACTS.search(r["rejected"]) or checks(r["task"],r["rejected"])):
            r["pair"]=False
        rows.append(r)
    return rows


if __name__=="__main__":
    rows=load(Path("runs/formal-02"),Path("runs/formal-cases"),tokenizer())
    for split in ("train","validation","test"):
        group=[r for r in rows if r["split"]==split]
        print(split,len(group),Counter(x["task"] for x in group))
        for task in sorted({r["task"] for r in group}):
            a=[r for r in group if r["task"]==task and r["pair"]]
            print(task,len(a),sum(x["a"]<=x["b"] for x in a),sum(x["gap"]<=.2 for x in a))
