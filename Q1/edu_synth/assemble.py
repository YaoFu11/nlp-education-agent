import argparse
from collections import Counter
from pathlib import Path

from .extension_review import SPLITS
from .util import digest,normalize,read_jsonl,write_json,write_jsonl


def assemble(root):
    target=root/"pilot"
    groups={}
    seen=set()
    texts=set()
    report={}
    for split in SPLITS:
        report[split]={}
        refs={}
        for kind in ("sft","preference"):
            directory=root/"reviewed"
            if split=="train" and kind=="preference":
                directory=root/"length_control/full"
                meta_path=directory/"metadata/train.jsonl"
            else:
                meta_path=directory/"metadata"/kind/(split+".jsonl")
            name=Path(kind)/(split+".jsonl")
            rows=read_jsonl(directory/name)
            meta=read_jsonl(meta_path)
            if len(rows)!=len(meta):
                raise ValueError("Length mismatch")
            for j,(r,m) in enumerate(zip(rows,meta)):
                sid=m["scenario_id"]
                if m["row"]!=j or groups.setdefault(m["split_group"],split)!=split:
                    raise ValueError("Group or row conflict")
                if (kind,sid) in seen:
                    raise ValueError("Duplicate scenario")
                seen.add((kind,sid))
                if kind=="sft":
                    refs[sid]=digest(r["messages"])
                    reply=r["messages"][-1]["content"]
                else:
                    if refs[sid]!=digest(r["prompt"]+r["chosen"]):
                        raise ValueError("Chosen differs from SFT")
                    reply=r["rejected"][0]["content"]
                if normalize(reply) in texts:
                    raise ValueError("Duplicate response")
                texts.add(normalize(reply))
            write_jsonl(target/name,rows)
            write_jsonl(target/"metadata"/name,meta)
            report[split][kind]=dict(count=len(rows),tasks=dict(Counter(m["task"] for m in meta)))
    report["groups"]=len(groups)
    write_json(target/"summary.json",report)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    print(assemble(p.parse_args().root))
