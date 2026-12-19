import argparse
import json
import math
import random
import time
from collections import Counter
from pathlib import Path

import torch
import torch.nn.functional as F
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

model_name = "Qwen/Qwen2.5-0.5B"
cache = Path.home()/".cache/huggingface/hub/models--Qwen--Qwen2.5-0.5B/snapshots/060db6499f32faf8b98477b0a26969ef7d8b9987"
source = str(cache) if cache.exists() else model_name
device = "mps" if torch.backends.mps.is_available() else "cpu"
dtype = torch.bfloat16 if device == "mps" else torch.float32
beta = 0.1


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
    tmp.replace(path)


def dataset(kind, split):
    def read(base):
        return [json.loads(x) for x in (base/kind/(split+".jsonl")).read_text().splitlines()]
    return [(m,r) for m,r in zip(read(Path("dataset/metadata")),read(Path("dataset")),strict=True)]


def base():
    return AutoModelForCausalLM.from_pretrained(source,dtype=dtype).to(device)


def encode(tok,prompt,answer):
    prefix = tok.apply_chat_template(prompt,tokenize=False,add_generation_prompt=True)
    full = tok.apply_chat_template(prompt+answer,tokenize=False,add_generation_prompt=False).rstrip("\n")
    ids = tok.encode(full,add_special_tokens=False)
    start = tok.encode(prefix,add_special_tokens=False)
    if ids[:len(start)]!=start or not 0<len(start)<len(ids)<=640 or ids[-1]!=tok.convert_tokens_to_ids("<|im_end|>"):
        raise ValueError("Invalid response boundary")
    return torch.tensor([ids],device=device),len(ids)-len(start)


def logp(model,seq):
    ids,n = seq
    logits = model(input_ids=ids[:,:-1],use_cache=False,logits_to_keep=n).logits[0]
    return -F.cross_entropy(logits.float(),ids[0,-n:],reduction="sum")


def snap(model):
    return {k:p.detach().cpu().clone() for k,p in model.named_parameters() if p.requires_grad}


def train(root,stage,steps,accum,lr):
    torch.manual_seed(42)
    tok = AutoTokenizer.from_pretrained(source)
    dpo = stage=="dpo"
    batch = dataset("preference" if dpo else "sft","train")
    random.Random(42).shuffle(batch)
    assert len(batch)==steps*accum==len({m["id"] for m,r in batch})
    keys = [m["id"] for m,r in batch]
    output = root/(stage+".json")
    report = dict(stage=stage,device=device,dtype=str(dtype),seed=42,lr=lr,accum=accum,steps=steps,ids=keys,
                  tasks=dict(Counter(m["task"] for m,r in batch)),multi=sum(m["multi"] for m,r in batch),history=[])
    if dpo:
        prev = json.loads((root/"sft.json").read_text())
        assert set(keys)<=set(prev["ids"]) and len(prev["history"])==250
        model = PeftModel.from_pretrained(base(),root/"sft",is_trainable=True)
        model.eval()
        data = [(encode(tok,r["prompt"],r["chosen"]),encode(tok,r["prompt"],r["rejected"])) for m,r in batch]
        ref = []
        start = time.monotonic()
        with torch.enable_grad():
            for a,b in data:
                ref.append([logp(model,a).detach().item(),logp(model,b).detach().item()])
        report.update(beta=beta,reference=ref,ref_seconds=time.monotonic()-start)
        print("Reference ready",report["ref_seconds"],flush=True)
    else:
        cfg = LoraConfig(r=8,lora_alpha=16,lora_dropout=.05,target_modules=["q_proj","v_proj"],task_type="CAUSAL_LM")
        model = get_peft_model(base(),cfg)
        model.train()
        data = [encode(tok,r["messages"][:-1],r["messages"][-1:]) for m,r in batch]
    model.peft_config["default"].base_model_name_or_path = model_name
    if dpo:
        valid = [(encode(tok,r["prompt"],r["chosen"]),encode(tok,r["prompt"],r["rejected"])) for m,r in dataset("preference","validation")]
        with torch.no_grad():
            fixed = torch.stack([logp(model,a)-logp(model,b) for a,b in valid])
    else:
        valid = [encode(tok,r["messages"][:-1],r["messages"][-1:]) for m,r in dataset("sft","validation")]
    report["validation"] = []
    best = math.inf
    params = [p for p in model.parameters() if p.requires_grad]
    report["trainable"] = sum(p.numel() for p in params)
    before = snap(model)
    assert before and all("lora_" in k for k in before)
    opt = torch.optim.AdamW(params,lr=lr,weight_decay=0,foreach=False)
    start = time.monotonic()
    for step in range(steps):
        opt.zero_grad(set_to_none=True)
        values = []
        for i in range(step*accum,(step+1)*accum):
            if dpo:
                a,b = data[i]
                margin = beta*((logp(model,a)-ref[i][0])-(logp(model,b)-ref[i][1]))
                loss = -F.logsigmoid(margin)
                if step==0 and abs(loss.item()-math.log(2))>.00001:
                    raise ValueError("Reference mismatch")
            else:
                loss = -logp(model,data[i])/data[i][1]
            (loss/accum).backward()
            values.append(loss.item())
        grad = torch.nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True)
        opt.step()
        record = dict(step=step+1,loss=sum(values)/accum,grad=grad.item(),seconds=time.monotonic()-start)
        report["history"].append(record)
        if (step+1)%125==0:
            model.eval()
            with torch.no_grad():
                if dpo:
                    gaps = torch.stack([logp(model,a)-logp(model,b) for a,b in valid])
                    score = -F.logsigmoid(beta*(gaps-fixed)).mean().item()
                else:
                    score = sum(-logp(model,v).item() for v in valid)/sum(v[1] for v in valid)
            report["validation"].append(dict(step=step+1,loss=score))
            assert math.isfinite(score)
            if score<best:
                best = score
                report["best_step"] = step+1
                model.save_pretrained(root/stage,save_embedding_layers=False)
            if not dpo:
                model.train()
        save(output,report)
        print(stage,record,flush=True)
    delta = sum((p-before[k]).square().sum().item() for k,p in snap(model).items())**.5
    assert delta>0 and math.isfinite(delta)
    report.update(delta=delta,seconds=time.monotonic()-start)
    model.peft_config["default"].base_model_name_or_path = model_name
    model.save_pretrained(root/(stage+"_last"),save_embedding_layers=False)
    save(output,report)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage",choices=["sft","dpo","both"],default="both")
    args = parser.parse_args()
    root = Path("runs/full")
    for name,n,acc,lr in [("sft",250,4,1e-4),("dpo",250,2,1e-5)]:
        if args.stage in (name,"both"):
            train(root,name,n,acc,lr)
            if device=="mps":
                torch.mps.empty_cache()
