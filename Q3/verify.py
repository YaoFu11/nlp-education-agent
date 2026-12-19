import json
from pathlib import Path
from collections import Counter
from exercises import CARDS,quiz,match,parse
from tutor import ROOT

for mode in ("api","local"):
    def read(case):
        return json.loads((ROOT/"runs"/mode/(case+".json")).read_text())
    roles=Counter()
    for case,*turns in json.loads((ROOT/"cases.json").read_text()):
        rows=read(case)
        assert len(rows)==len(turns)
        for r,text in zip(rows,turns):
            if text=="/memory":
                continue
            assert r["input"]==text
            for trace in r["trace"]:
                roles[trace["agent"]]+=1
                assert trace["choice"] in trace["options"]
    assert len(roles)==5
    assert read("恢复")[-1]["after"]["TF-IDF"]["m"]==.35
    assert "辨析" in read("恢复")[-1]["reply"]
    assert read("无记忆")[-1]["input"]==read("自适应")[-1]["input"]
    assert "基础题" in read("无记忆")[-1]["reply"]
    assert "中级题" in read("自适应")[-1]["reply"]
    assert read("自适应")[-1]["after"]["二元组"]["m"]==.8285
    assert read("提示")[-1]["after"]["精确率"]["m"]==.575
    assert read("反问")[-1]["after"]["精确率"]["attempts"]==0
    assert read("歧义")[-1]["after"]["TF-IDF"]["m"]==.65
    assert read("逆序")[-1]["after"]["TF-IDF"]["m"]==.65
    assert "20" not in read("约束")[-1]["reply"] and "5" not in read("约束")[-1]["reply"]
    assert [read("记忆修订")[i]["after"]["TF-IDF"]["status"] for i in (1,3,5,7)]==["suspected","active","improving","resolved"]
    assert len(json.loads(read("跨主题")[-1]["reply"])["states"])==2
    print(mode,roles)
