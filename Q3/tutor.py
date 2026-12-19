import json
import math
import re
import sqlite3
import uuid
from collections import Counter
from pathlib import Path
from models import DATA,ROOT,Model
from exercises import CARDS,ALIASES,UNITS,LEVELS,quiz,parse,match

UNITS_FILE = ROOT/"knowledge.jsonl"
UNITS_DATA = list(map(json.loads,UNITS_FILE.read_text().splitlines()))
INTENTS = ["讲解","出题","提示","诊断作答","学习评价","反馈建议","调整难度出题","澄清需求"]


def words(text):
    return re.findall("[a-z0-9]+|[一-鿿]",text.lower())


INDEX = [Counter(words(u["knowledge_point"]+" "+u["content"]+" "+" ".join(u["learning_objectives"]))) for u in UNITS_DATA]
AVG = sum(map(lambda x:sum(x.values()),INDEX))/len(INDEX)


def search(text):
    terms = set(words(text))-set("的了我请讲解释一个什么是")
    scores = Counter()
    for term in terms:
        df = sum(term in x for x in INDEX)
        for i,x in enumerate(INDEX):
            if x[term]:
                scores[i] += math.log((len(INDEX)+1)/(df+.5))*x[term]*2.2/(x[term]+1.2*(.25+.75*sum(x.values())/AVG))
    return [i for i,v in scores.most_common(3) if v>=3]


def initial():
    return dict(m=.5,attempts=0,recent=[],status="unknown",level=0,issued=0)


def update(z,ok,trap,hints):
    alpha = .15 if hints else .3
    z["m"] = round((1-alpha)*z["m"]+alpha*int(ok),6)
    z["attempts"] += 1
    z["recent"] = (z["recent"]+[int(ok) if not hints else None])[-3:]
    if trap:
        z["status"] = "suspected" if z["status"]=="unknown" else "active"
    elif ok and not hints:
        z["status"] = {"active":"improving","suspected":"improving","improving":"resolved"}.get(z["status"],z["status"])
    if z["recent"][-2:]==[0,0] or z["status"] in ("active","suspected"):
        z["level"] = 0
    elif z["attempts"]>=3 and z["recent"][-2:]==[1,1]:
        z["level"] = min(z["level"]+1,int(z["m"]>=.7)+int(z["m"]>=.85))


class Tutor:
    def __init__(self,model,path):
        self.model = model
        self.db = sqlite3.connect(path)
        self.db.executescript("CREATE TABLE IF NOT EXISTS learners(id TEXT PRIMARY KEY,state TEXT);CREATE TABLE IF NOT EXISTS events(id TEXT,session TEXT,turn TEXT);")

    def read(self,user):
        row = self.db.execute("SELECT state FROM learners WHERE id=?",(user,)).fetchone()
        return json.loads(row[0]) if row else dict(topic=None,profile={},states={},pending=None,history=[],session=uuid.uuid4().hex)

    def step(self,user,text):
        if not user.strip() or not text.strip() or len(text)>500:
            raise ValueError("请输入学生编号和 1–500 字的消息")
        s = self.read(user)
        trace = []
        before = json.loads(json.dumps(s["states"]))
        if text=="/forget":
            with self.db:
                for table in ("events","learners"):
                    self.db.execute("DELETE FROM "+table+" WHERE id=?",(user,))
            return dict(reply="已删除本地学习记录。")
        if text=="/new":
            s.update(session=uuid.uuid4().hex,pending=None,history=[])
            reply = "新会话已开启，保留学习进度。"
        elif text.startswith("/profile "):
            s["profile"]["preference"] = text[9:][:100]
            reply = "已更新学习目标和偏好。"
        elif text=="/memory":
            return dict(reply=json.dumps(dict(profile=s["profile"],states=s["states"]),ensure_ascii=False))
        else:
            reply = self.act(s,text,trace)
            s["history"] = (s["history"]+[[text,reply]])[-6:]
        event = dict(input=text,reply=reply,trace=trace,before=before,after=s["states"],topic=s["topic"])
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO learners VALUES(?,?)",(user,json.dumps(s)))
            self.db.execute("INSERT INTO events VALUES(?,?,?)",(user,s["session"],json.dumps(event)))
        return event

    def act(self,s,text,trace):
        q = s["pending"]
        hits = [t for t,a in ALIASES.items() if any(x in text.lower() for x in a)]
        topic = hits[0] if len(hits)==1 else s["topic"]
        z = s["states"].get(topic,initial())
        def ask(role,options,**data):
            ctx = dict(topic=topic,student=text,profile=s["profile"],memory=z.copy(),**data)
            choice,record = self.model.choose(role,ctx,options)
            trace.append(record)
            return choice
        route = ask("director",INTENTS,question=q["question"] if q else None,recent=s["history"][-2:])
        if len(hits)>1:
            return "请先选一个要练习的知识点："+"、".join(hits)
        values = parse(text,len(q["answer"])) if q else None
        if q and values is not None:
            route = "诊断作答"
        elif "提示" in text and q and "不要提示" not in text:
            route = "提示"
        elif re.search("别出题|不要出题|不出题",text):
            route = "讲解"
        elif re.search("再来一道|再考我|出一道|换一道|再出一|给我?一道|出题|考考我",text):
            route = "出题"
        elif re.search("讲解|解释|什么是",text):
            route = "讲解"
        elif q and not hits and not re.search("反馈|建议|评价|进度|提高难度|更难|简单|降低难度|继续练习",text):
            route = "诊断作答"
        elif route in ("出题","调整难度出题") and not hits and not re.search("题|考|练习|难|简单",text):
            route = "澄清需求"
        trace[0]["effective"] = route
        if route=="提示" and not q:
            return "当前没有待答题，请先出一道题。"
        if route=="提示" and q and topic==q["topic"]:
            q["hints"] += 1
            return ask("tutor",[q["hint"],"从题干标出已知量。"+q["hint"]],question=q["question"])
        if route=="诊断作答" or (route=="学习评价" and q):
            if not q or q["topic"]!=topic:
                return "没有对应的待答题，请先指定知识点出题。"
            if values is None:
                return "暂不能可靠解析，请单独提交数值、分数或百分数；多项按题目顺序用逗号分隔。原题保留。"
            ok = match(values,q["answer"])
            trap = not ok and q["level"]==0 and match(values,q["trap"])
            evidence = ("结果正确。" if ok else "数值与标准答案不一致。")
            choices = [evidence,evidence+"可用定义重新核对。"]
            if trap:
                evidence += "结果与“"+CARDS[topic][2]+"”的模式相符，需再验证。"
                choices = [evidence,evidence+"请写出你的计算过程。"]
            diag = ask("assessment",choices,question=q["question"],gold=q["answer"],submitted=values,correct=ok,pattern=trap)
            old = z["status"]
            prior_level = z["level"]
            update(z,ok,trap,q["hints"])
            if q["level"]!=0:
                z["status"] = old
            if z["level"]>prior_level and q["level"]<prior_level:
                z["level"] = prior_level
            s["pending"] = None
            moves = ["请用一句话说明解题依据。","请尝试自己构造一道同类题。"] if ok else [q["hint"]+"再做一道同类题。",CARDS[topic][0]+"请对照定义检查代入量。"]
            action = ask("feedback",moves,diagnosis=diag,score=int(ok))
            return diag+action+" 推荐下一题难度："+LEVELS[z["level"]]+"。"
        if route in ("出题","调整难度出题") and not hits and re.search("[A-Za-z]{2,}",text):
            return "未确认要练习的主题，请指定："+"、".join(CARDS)
        if route in ("出题","调整难度出题") and topic:
            s["topic"] = topic
            s["states"][topic] = z
            level = next((i for i,k in enumerate(LEVELS) if k in text),z["level"])
            if "更难" in text or "提高难度" in text:
                level = min(2,level+1)
            if "简单" in text or "降低难度" in text:
                level = max(0,level-1)
            cards = [quiz(topic,z["issued"],level,i) for i in range(2)]
            selected = ask("quiz",[c["question"] for c in cards],source=UNITS_DATA[UNITS[topic]]["unit_id"],objective=CARDS[topic][0])
            s["pending"] = next(c for c in cards if c["question"]==selected)
            z["issued"] += 1
            pre = "上次结果提示可能存在“"+CARDS[topic][2]+"”，这次重点辨析。\n" if z["status"] in ("active","suspected") else ""
            return pre+selected
        if route in ("反馈建议","学习评价") and topic:
            if not z["attempts"]:
                return "暂无该主题的有效作答，请先完成一道练习。"
            return f"已作答{z['attempts']}次，建议难度为{LEVELS[z['level']]}。"+ask("feedback",["按定义复核最近一题。","先不看提示，独立完成下一题。"])
        if route=="讲解" or not topic:
            if hits or (topic and re.search("这个|继续|刚才|上次",text)):
                if q and q["topic"]!=topic:
                    s["pending"] = None
                if q and q["topic"]==topic:
                    q["hints"] += 1
                s["topic"] = topic
                a,b,_ = CARDS[topic]
                return ask("tutor",[a+" "+b,b+" "+a],source=UNITS_DATA[UNITS[topic]]["content"][:600])
            ids = search(text)
            if ids and route=="讲解" and any(len(w)>1 and w in UNITS_DATA[i]["knowledge_point"].lower() for i in ids for w in words(text)):
                choices = [UNITS_DATA[i]["knowledge_point"] for i in ids]
                choice = ask("tutor",choices)
                unit = UNITS_DATA[ids[choices.index(choice)]]
                return "候选教材摘录，请核对主题："+choice+"\n"+unit["content"][:650]+"\n"+unit["source"]["source_url"]
        return "请明确需求。可练习："+ "、".join(CARDS)+"。如需批改，请单独输入当前题的数值答案。"


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--mode",choices=["api","local"],default="local")
    p.add_argument("--student",required=True)
    a=p.parse_args()
    (ROOT/"runs").mkdir(exist_ok=True)
    bot=Tutor(Model(a.mode),ROOT/"runs/learners.sqlite")
    print("可练习："+ "、".join(CARDS)+"。命令 /new、/profile 偏好、/memory、/forget、/quit")
    while True:
        msg=input("> ").strip()
        if msg=="/quit":
            break
        if msg:
            print(bot.step(a.student,msg)["reply"])
