import json
import math
from pathlib import Path
from safetensors.torch import load_file
from train import dataset

root = Path("runs/full")
out = Path("results/full")
metrics = json.loads((out/"metrics.json").read_text())
responses = json.loads((out/"responses.json").read_text())
assert len(responses)==7
contexts = {}
for split in ("train","validation","test"):
    rows = dataset("sft",split)
    current = {m["id"]:r["messages"] for m,r in rows}
    assert len(current)==len(rows) and not set(current).intersection(contexts)
    contexts.update(current)
    for m,r in dataset("preference",split):
        assert current[m["id"]]==r["prompt"]+r["chosen"]
        assert r["chosen"]!=r["rejected"]


def weights(name):
    w = load_file(root/name/"adapter_model.safetensors")
    assert sum(p.numel() for p in w.values())==540672
    assert all(p.isfinite().all() for p in w.values())
    return w


for stage,kind,n in [("sft","sft",1000),("dpo","preference",500)]:
    run = json.loads((root/(stage+".json")).read_text())
    assert len(run["ids"])==len(set(run["ids"]))==n
    assert set(run["ids"])=={m["id"] for m,r in dataset(kind,"train")}
    assert len(run["history"])==250 and run["delta"]>0 and run["accum"]*250==n
    assert run["multi"]==round(.4*n) and len(run["tasks"])==7
    assert [v["step"] for v in run["validation"]]==[125,250]
    best = min(run["validation"],key=lambda v:v["loss"])
    assert best["step"]==run["best_step"]
    measured = metrics["validation"][stage]["ce" if stage=="sft" else "dpo_loss"]
    assert abs(best["loss"]-measured)<.005
    selected = weights(stage)
    last = weights(stage+"_last")
    if run["best_step"]==250:
        assert all((v==last[k]).all() for k,v in selected.items())
    if stage=="dpo":
        assert len(run["reference"])==n
        assert abs(run["history"][0]["loss"]-math.log(2))<1e-5
        sft = weights("sft")
        delta = sum((p-sft[k]).square().sum().item() for k,p in last.items())**.5
        assert math.isclose(delta,run["delta"],rel_tol=1e-5)
    print(stage,n,best)
for name in ("base","sft","dpo"):
    for split,n in [("validation",62),("test",63)]:
        assert metrics[split][name]["samples"]==125 and metrics[split][name]["pairs"]==n
    assert all(name in item for item in responses.values())
    print(name,"responses reaching token limit",sum(item[name+"_tokens"]==128 for item in responses.values()))
