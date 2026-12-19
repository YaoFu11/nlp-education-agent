import argparse
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .__main__ import budget_type,exclusive
from .client import Ledger,LiveClient,provider_config
from .contracts import InvalidOutput,plain,require
from .extension import plan,ballot,validation
from .quality import checks
from .util import ROOT,digest,normalize,read_json,read_jsonl,write_json,write_jsonl
from .workload import compare_levels

MARK=re.compile("⟦[A-Z]⟧")
NUMBER=re.compile(r"[0-9]+(?:[./][0-9]+)*")


def protect(row,key):
    text=row[key]
    case=row["case"]
    fixed=[case[k] for k in ("stem","solution","correct_step","wrong_step")]
    if row["next_case"]:
        fixed.extend([row["next_case"]["stem"],row["next_case"]["hint"]])
    tokens={}
    def hide(m):
        tag="⟦"+chr(65+len(tokens))+"⟧"
        tokens[tag]=m.group()
        return tag
    pattern="|".join(map(re.escape,sorted(fixed,key=len,reverse=True)))+"|"+NUMBER.pattern
    return re.sub(pattern,hide,text),tokens


def restore(row,key,text):
    _,tokens=protect(row,key)
    require(plain(text,550) and MARK.findall(text)==list(tokens),"protected segments")
    remainder=MARK.sub("",text)
    require(not NUMBER.search(remainder) and not re.search("[⟦⟧]|占位符|原稿|改写稿|左侧回答|右侧回答",remainder),"new values or markers")
    candidate=MARK.sub(lambda m:tokens[m.group()],text.strip())
    require(not checks(row["task"],candidate),"quality flags")
    return candidate


def order(row):
    if int(digest(row["scenario_id"])[0],16)%2:
        return {"left":"chosen","right":"rejected"}
    return {"right":"chosen","left":"rejected"}


def rewrite(row,flash):
    slots=order(row)
    base=max(len(row["chosen"]),len(row["rejected"]))
    target="chosen" if int(digest(row["scenario_id"])[1],16)%2 else "rejected"
    request=dict(topic=row["topic"],task=row["task"])
    for side,key in slots.items():
        masked,blocks=protect(row,key)
        request[side]=dict(draft=masked,fixed=blocks,target_chars=round(base*(1.1 if key==target else .93)))
    def validate(obj):
        result={key:restore(row,key,obj.get(side)) for side,key in slots.items()}
        require(normalize(result["chosen"])!=normalize(result["rejected"]),"duplicate")
        return result
    return flash.call("teacher_style",request,950,validate)


def critique(obj):
    for side in ("left","right"):
        require(isinstance(obj.get(side),dict) and all(type(obj[side].get(k)) is bool for k in ("facts","preserved","natural")),"missing checks")
    require(plain(obj.get("reason"),500),"missing reason")
    return obj


def approved(review):
    return all(review[k] for k in ("facts","preserved","natural"))


def process(base,flash,plus):
    r=dict(base)
    try:
        def student(obj):
            text=obj.get("request")
            require(plain(text,120) and not NUMBER.search(text.replace(base["topic"],"")),"invalid request")
            return text.strip()
        req=flash.call("request_style",dict(topic=r["topic"],request=r["original"]),160,student)
        r["prompt"]=r["history"]+[dict(role="user",content=r["prefix"]+"\n"+req)]
        r["rewritten"]=normalize(req)!=normalize(r["original"])
        alt=rewrite(base,flash)
        r["drafts"]=alt
        payload=dict(dialogue=r["prompt"])
        for side,key in order(base).items():
            payload[side]=dict(before=base[key],after=alt[key])
        review=plus.call("teacher_check",payload,450,critique)
        r["critique"]=review
        for side,key in order(base).items():
            if approved(review[side]):
                r[key]=alt[key]
        r["review"]=plus.call("extension_check",dict(original=r["original"],dialogue=r["prompt"],candidate=r["chosen"]),320,validation)
        if not all(r["review"][k] for k in ("equivalent","correct","follows")):
            return r
        if not all(approved(review[k]) for k in ("left","right")):
            r["pair_blocked"]="style_review"
            return r
        if r["task"]=="adapt":
            r["votes"]=compare_levels(plus,r)
        else:
            votes=[]
            for side in "AB":
                replies={side:r["chosen"],"B" if side=="A" else "A":r["rejected"]}
                v=plus.call("extension_vote",dict(dialogue=r["prompt"],replies=replies),320,ballot)
                votes.append(dict(v,side=side))
            r["votes"]=votes
    except InvalidOutput as exc:
        r["error"]=str(exc)
    return r


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--knowledge",type=Path,required=True)
    p.add_argument("--run-dir",type=Path,required=True)
    p.add_argument("--ledger-file",type=Path,required=True)
    p.add_argument("--budget",type=budget_type,required=True)
    args=p.parse_args()
    root=args.run_dir.resolve()
    records=plan(read_jsonl(args.knowledge),2601,True,12)
    providers=[provider_config(k) for k in ("dashscope","dashscope-plus")]
    snapshot=dict(plans=digest(records),seed=2601,offset=12,controlled=True,providers=providers,
                  code=digest(Path(__file__).read_text()),ledger=str(args.ledger_file.resolve()),
                  prompts={k:digest((ROOT/"prompts"/(k+".txt")).read_text()) for k in
                           ("request_style","teacher_style","teacher_check","extension_check","extension_vote","workload")})
    with exclusive(root):
        if (root/"run.json").exists() and read_json(root/"run.json")!=snapshot:
            raise ValueError("Choose a new directory")
        write_json(root/"run.json",snapshot)
        ledger=Ledger(args.ledger_file.resolve(strict=True),args.budget,digest(str(root)))
        try:
            flash,plus=[LiveClient(ledger,config) for config in providers]
            def one(r):
                path=root/"records"/(r["scenario_id"]+".json")
                if not path.exists():
                    write_json(path,process(r,flash,plus))
                return read_json(path)
            with ThreadPoolExecutor(max_workers=12) as pool:
                rows=list(pool.map(one,records))
            write_jsonl(root/"records.jsonl",rows)
        finally:
            costs=dict(cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8),
                       cumulative=round(sum(x["estimated_spend"] for x in ledger.stats()),8))
            write_json(root/"billing.json",costs)
            print(costs)
            ledger.close()


if __name__=="__main__":
    main()
