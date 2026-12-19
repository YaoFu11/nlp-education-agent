import json
import torch
from pathlib import Path
from train import AutoTokenizer, PeftModel, base, source, dataset, encode, logp, device, save, beta

root = Path("runs/full")
out = Path("results/full")


@torch.no_grad()
def evaluate():
    tok = AutoTokenizer.from_pretrained(source)
    samples = {}
    for m,r in dataset("sft","test"):
        samples.setdefault(m["task"],dict(id=m["id"],prompt=r["messages"][:-1]))
    stats = {"validation":{},"test":{}}
    reference = {}
    for stage in ["base","sft","dpo"]:
        model = base()
        if stage!="base":
            model = PeftModel.from_pretrained(model,root/stage)
        model.eval()
        for split in stats:
            seqs = [encode(tok,r["messages"][:-1],r["messages"][-1:]) for m,r in dataset("sft",split)]
            pairs = [(m["id"],encode(tok,r["prompt"],r["chosen"]),encode(tok,r["prompt"],r["rejected"])) for m,r in dataset("preference",split)]
            total = sum(-logp(model,s).item() for s in seqs)
            margins = {}
            correct = 0
            for sid,a,b in pairs:
                x,y = logp(model,a).item(),logp(model,b).item()
                margins[sid] = x-y
                correct += int(x/a[1]>y/b[1])
            stats[split][stage] = dict(ce=total/sum(n for _,n in seqs),samples=len(seqs),pairs=len(pairs),
                                preferred=correct,preference_accuracy=correct/len(pairs))
            if stage=="sft":
                reference[split] = margins
            if stage=="dpo":
                diffs = torch.tensor([beta*(v-reference[split][k]) for k,v in margins.items()])
                stats[split][stage].update(dpo_loss=-torch.nn.functional.logsigmoid(diffs).mean().item(),
                                    improved_relative_margins=int((diffs>0).sum()))
            save(out/"metrics.json",stats)
            save(out/(split+"_"+stage+"_margins.json"),margins)
            print(split,stage,stats[split][stage],flush=True)
        for item in samples.values():
            prompt = tok.apply_chat_template(item["prompt"],tokenize=False,add_generation_prompt=True)
            ids = tok(prompt,return_tensors="pt",add_special_tokens=False).to(device)
            answer = model.generate(**ids,do_sample=False,max_new_tokens=128,
                                    eos_token_id=[tok.eos_token_id,tok.convert_tokens_to_ids("<|im_end|>")],
                                    pad_token_id=tok.pad_token_id)[0,ids.input_ids.shape[1]:]
            item[stage] = tok.decode(answer,skip_special_tokens=True)
            item[stage+"_tokens"] = len(answer)
        save(out/"responses.json",samples)
        del model
        if device=="mps":
            torch.mps.empty_cache()


if __name__=="__main__":
    evaluate()
