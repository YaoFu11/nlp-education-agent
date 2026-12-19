import json
import sys
from tutor import ROOT,Model,Tutor

mode=sys.argv[1]
model=Model(mode)
folder=ROOT/"runs"/mode
folder.mkdir(parents=True,exist_ok=True)
for case,*turns in json.loads((ROOT/"cases.json").read_text()):
    bot=Tutor(model,folder/"students.sqlite")
    bot.step(case,"/forget")
    result=[]
    for text in turns:
        if text=="/new":
            bot.db.close()
            bot=Tutor(model,folder/"students.sqlite")
        result.append(bot.step(case,text))
    (folder/(case+".json")).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(case,result[-1]["reply"][:65],flush=True)
    bot.db.close()
