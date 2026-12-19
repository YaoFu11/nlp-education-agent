import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT.parents[1]/"nlp-education-synthesis"
sys.path.insert(0,str(ROOT.parent/"Q1"))
from edu_synth.client import Ledger, LiveClient, provider_config
from edu_synth.util import digest


class Model:
    def __init__(self,mode):
        self.mode = mode
        if mode=="api":
            (ROOT/"runs").mkdir(exist_ok=True)
            self.ledger = Ledger(ROOT/"runs/billing.sqlite",5,"Q3")
        elif mode=="local":
            import torch
            from transformers import AutoTokenizer,AutoModelForCausalLM
            from peft import PeftModel
            source = "Qwen/Qwen2.5-0.5B"
            self.tok = AutoTokenizer.from_pretrained(source,local_files_only=True)
            device = "mps" if torch.backends.mps.is_available() else "cpu"
            model = AutoModelForCausalLM.from_pretrained(source,local_files_only=True,dtype=torch.bfloat16 if device=="mps" else torch.float32)
            self.llm = PeftModel.from_pretrained(model,str(DATA/"runs/full/dpo")).to(device).eval()
        else:
            raise ValueError(mode)

    def choose(self,role,context,options):
        letters = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",options))
        assert 0<len(options)==len(letters)
        system = "\n".join((ROOT/"prompts"/(f+".txt")).read_text() for f in [role,"format"])
        payload = json.dumps(dict(state=context,choices=letters),ensure_ascii=False)
        messages = [dict(role="system",content=system),dict(role="user",content=payload)]
        if self.mode=="local":
            import torch
            text = self.tok.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
            inputs = self.tok(text,return_tensors="pt").to(self.llm.device)
            with torch.no_grad():
                logits = self.llm(**inputs,logits_to_keep=1).logits[0,-1]
            letter = max(letters,key=lambda x:logits[self.tok.convert_tokens_to_ids(x)].item())
            name = "Q2-DPO"
        else:
            cfg = provider_config("dashscope-plus" if role in ("assessment","quiz") else "dashscope")
            name = cfg["model"]
            request = dict(cfg["options"],model=name,messages=messages,temperature=0,max_tokens=8)
            key = digest(request)
            result = self.ledger.lookup(key)
            if result is None:
                reserve = LiveClient.price(cfg,len(payload.encode())+len(system.encode())+512,8)
                rid = self.ledger.start(key,role,cfg,request,reserve)
                try:
                    result = LiveClient.fetch(cfg,request)
                    usage = result["usage"]
                    charge = LiveClient.price(cfg,usage["prompt_tokens"],usage["completion_tokens"])
                except Exception:
                    self.ledger.finish(rid,key,"error",None,{},None)
                    raise
                self.ledger.finish(rid,key,"valid",charge,usage,result)
            letter = result["choices"][0]["message"]["content"].strip()
            if letter not in letters:
                raise ValueError("Unrecognized choice")
        return letters[letter],dict(agent=role,model=name,context=context,options=letters,choice=letter)
