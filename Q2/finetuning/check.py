import json
import math
from pathlib import Path
from safetensors.torch import load_file
from toy import dataset

root = Path("runs/toy")
out = Path("results/toy")
metrics = json.loads((out/"metrics.json").read_text())
responses = json.loads((out/"responses.json").read_text())
assert len(responses)==7
seen = set()
weights = {}
for stage,kind,n,steps in [("sft","sft",120,30),("dpo","preference",40,20)]:
    run = json.loads((root/(stage+".json")).read_text())
    ids = set(run["ids"])
    assert len(ids)==n and not ids & seen
    assert ids <= {m["id"] for m,r in dataset(kind,"train")}
    assert not ids & {m["id"] for split in ("validation","test") for m,r in dataset(kind,split)}
    assert len(run["history"])==steps and run["delta"]>0
    assert run["multi"]==round(.4*n) and len(run["tasks"])==7
    if stage=="dpo":
        assert abs(run["history"][0]["loss"]-math.log(2))<1e-5
    seen.update(ids)
    weights[stage] = load_file(root/stage/"adapter_model.safetensors")
    assert sum(p.numel() for p in weights[stage].values())==540672
    assert all(p.isfinite().all() for p in weights[stage].values())
delta = sum((p-weights["sft"][k]).square().sum().item() for k,p in weights["dpo"].items())**.5
assert math.isclose(delta,run["delta"],rel_tol=1e-5)
for name in ("base","sft","dpo"):
    assert metrics[name]["samples"]==125 and metrics[name]["pairs"]==62
    assert all(name in item for item in responses.values())
    print(name,"responses reaching token limit",sum(item[name+"_tokens"]==128 for item in responses.values()))
print("Passed",len(seen),"unique training contexts, adapter distance",delta)
