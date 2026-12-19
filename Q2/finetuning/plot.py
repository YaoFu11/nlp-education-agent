import json
from pathlib import Path
from statistics import mean
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

out = Path("results/full")
out.mkdir(parents=True,exist_ok=True)
fig,axes = plt.subplots(1,2,figsize=(11,4.3),layout="constrained")
for ax,key,title,color in zip(axes,["sft","dpo"],["SFT   /   Cross-entropy","DPO   /   Preference loss"],["#126677","#a34424"]):
    run = json.loads(Path("runs/full",key+".json").read_text())
    report = {k:v for k,v in run.items() if k!="reference"}
    losses = [r["loss"] for r in report["history"]]
    steps = list(range(1,len(losses)+1))
    report.update(first_five=mean(losses[:5]),last_five=mean(losses[-5:]))
    print(key,report["first_five"],report["last_five"],run["tasks"],run["multi"],run["seconds"],run["delta"])
    (out/(key+".json")).write_text(json.dumps(report,indent=2))
    ax.set_title(title,loc="left",weight="bold",pad=12)
    ax.plot(steps,losses,color=color,alpha=.45,marker="o",ms=4,label="Step loss")
    ax.plot(steps[4:],[mean(losses[i-4:i+1]) for i in range(4,len(losses))],lw=2.5,color=color,label="5-step mean")
    if key=="dpo":
        ax.axhline(.693147,color="#646464",ls="--",lw=1,label="Initial log(2)")
    ax.axvline(run["best_step"],ls=":",color="#353535",label="Selected step")
    ax.set_xlabel("Optimizer step")
    ax.spines[["top","right"]].set_visible(False)
    ax.grid(axis="y",alpha=.18)
    ax.legend(frameon=False,fontsize=8)
fig.savefig(out/"loss.png",dpi=190)
