import argparse
from hashlib import sha256
from pathlib import Path
from jinja2.sandbox import ImmutableSandboxedEnvironment
from .release_data import tokenizer,chat
from .release_select import TARGETS,near
from .util import normalize,read_jsonl,read_json,write_json,digest


def check(condition,detail):
    if not condition:
        raise ValueError(detail)


def verify(root,path):
    t=tokenizer(path)
    config=path.with_name("tokenizer_config.json")
    env=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True)
    template=env.from_string(read_json(config)["chat_template"])
    def length(turns):
        rendered=template.render(messages=turns,tools=None,add_generation_prompt=False)
        check(rendered==chat(turns),"Template mismatch")
        return len(t.encode(rendered,add_special_tokens=False).ids)
    sources={u["unit_id"]:u for u in read_jsonl(root/"sources.jsonl")}
    groups={}
    answers=set()
    prompts=set()
    rows=[]
    totals={}
    for split,targets in TARGETS.items():
        positives={}
        pairs=set()
        for k,n in zip(("sft","preference"),targets):
            file=Path(k)/(split+".jsonl")
            data=read_jsonl(root/file)
            meta=read_jsonl(root/"metadata"/file)
            check(len(data)==len(meta)==n,file)
            totals[str(file)]=n
            for i,(r,m) in enumerate(zip(data,meta)):
                sid=m["id"]
                u=sources[m["unit_id"]]
                check(u["split"]==split and m["row"]==i and u["split_group"]==m["split_group"],sid)
                check(groups.setdefault(m["split_group"],split)==split,sid)
                if k=="sft":
                    turns=r["messages"]
                    check(len(turns)==(4 if m["multi"] else 2),sid)
                    for j,msg in enumerate(turns):
                        check(msg["role"]==("user","assistant")[j%2] and msg["content"].strip(),sid)
                    key=digest(turns[:-1])
                    check(key not in prompts and sid not in positives,sid)
                    prompts.add(key)
                    positives[sid]=turns
                    text=turns[-1]["content"]
                    rows.append(dict(prompt=turns[:-1],chosen=text,id=sid))
                    size=length(turns)
                else:
                    check(sid not in pairs and r["prompt"]+r["chosen"]==positives[sid],sid)
                    pairs.add(sid)
                    check(len(r["rejected"])==1 and r["rejected"][0]["role"]=="assistant",sid)
                    text=r["rejected"][0]["content"]
                    size=max(length(positives[sid]),length(r["prompt"]+r["rejected"]))
                    check(sorted(v["side"] for v in m["review"])==["A","B"],sid)
                    check(all(v["winner"]==v["side"] for v in m["review"]),sid)
                check(size==m["tokens"] and size<=1024 and normalize(text) and normalize(text) not in answers,sid)
                answers.add(normalize(text))
    conflicts=near(rows)
    check(not conflicts,[(rows[i]["id"],rows[j]["id"]) for i,j in conflicts][:5])
    hashes={str(f.relative_to(root)):sha256(f.read_bytes()).hexdigest() for f in sorted(root.rglob("*.jsonl"))}
    write_json(root/"verification.json",dict(counts=totals,unique_prompts=len(prompts),unique_final_responses=len(answers),
        split_groups=len(groups),near_duplicates=len(conflicts),template_match=True,tokenizer_revision=path.parent.name,sha256=hashes))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,default="dataset")
    p.add_argument("--tokenizer",type=Path)
    a=p.parse_args()
    verify(a.output,a.tokenizer or next(Path.home().glob(".cache/huggingface/hub/models--Qwen--Qwen2.5-0.5B/snapshots/*/tokenizer.json")))
