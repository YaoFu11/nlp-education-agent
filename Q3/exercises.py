import math
import re
from fractions import Fraction

CARDS = {
"TF-IDF":("TF 是词在当前文档内的频次，DF 是含该词的文档数。这里取原始词频和无平滑 IDF=ln(N/DF)。","若某词在一篇文章出现 7 次，整个语料有 4 篇包含它，则该篇 TF=7，语料 DF=4。","TF 与 DF 次序颠倒"),
"二元组":("长度 L 的序列不补边界时，有 L−n+1 个连续 n 元组位置（L≥n）。","A B C 有 AB、BC 两个相邻位置，最后一个词没有右邻。","把最后一个词也当作合法起点"),
"精确率":("精确率 P=TP/(TP+FP)，分母是预测为正的数量。","若预测为正的 5 项中 3 项正确，则精确率为 3/5。","混用精确率与召回率"),
"召回率":("召回率 R=TP/(TP+FN)，分母是实际为正的数量。","若实际为正的 6 项中找到 3 项，则召回率为 3/6。","混用召回率与精确率"),
"F1":("F1=2TP/(2TP+FP+FN)，这里分母非零。","TP=3，FP=1，FN=2 时，F1=6/9。","遗漏分母中的一项"),
"缩放点积注意力":("标准缩放点积注意力在 softmax 之前将查询和键的点积除以键维度的平方根。","若点积为 6，键维度为 4，缩放后得分为 3。","直接除以维度")
}
ALIASES = {"TF-IDF":("tf-idf","tfidf","词频","逆文档频率"),"二元组":("二元组","bigram","n-gram"),"精确率":("精确率","precision","查准率"),"召回率":("召回率","recall","查全率"),"F1":("f1",),"缩放点积注意力":("attention","注意力")}
UNITS = dict(zip(CARDS,[116,117,112,112,113,73]))
LEVELS = ["基础","中级","高级"]


def quiz(topic,k,level,variant):
    if topic=="TF-IDF":
        t,d,n = 5+k,20+2*k,100+10*k
        stem = f"共{n}篇文档，其中{d}篇含某词，该词在当前文档出现{t}次。"
        if variant:
            stem = f"某词在本篇出现{t}次，在全部{n}篇中有{d}篇出现。"
        task,answer,trap,hint = [
            ("按 TF、DF 顺序写原始词频和文档频率。",[t,d],[d,t],"先区分计数单位是次数还是篇数。"),
            ("求该词的 TF-IDF，使用 TF×ln(N/DF)。",[t*math.log(n/d)],[d*math.log(n/t)],"先求总篇数与含词篇数的比值。"),
            ("新增100篇不含该词的文档，按 TF×ln(N/DF) 求原文档权重的增量。",[t*math.log((n+100)/n)],[0],"比较增量前后的两个对数，注意哪些量不变。")
        ][level]
    elif topic=="二元组":
        n = 33+k
        stem = f"有{n}个词元，不补边界，按位置计数。"
        task,answer,trap,hint = [
            ("有多少个连续二元组？",[n-1],[n],"检查最后一个词能否作为起点。"),
            ("连续二元组与三元组的数量之和是多少？",[2*n-3],[2*n],"分别确定两种窗口最后的合法起点。"),
            ("在第10个词后断句，禁止跨句。两句中连续二元组和三元组的总数是多少？",[2*n-6],[2*n-3],"把两个句子分别计算，再相加。")
        ][level]
        if variant:
            stem += "把句子看成一列格子。"
    elif topic=="缩放点积注意力":
        x = 8+k
        stem = f"键维度为4，某个查询与一个键的点积为{x}。"
        task,answer,trap,hint = [
            ("求 softmax 前的缩放得分。",[x/2],[x/4],"先对键维度开平方。"),
            ("另一键点积为4，求两者缩放得分之差（前减后）。",[(x-4)/2],[(x-4)/4],"两个点积都要先缩放。"),
            ("仅有两个键，另一键点积为4，求第一个键的 softmax 权重。",[1/(1+math.exp((4-x)/2))],[],"先缩放，再利用 softmax 对平移不变。")
        ][level]
        if variant:
            stem += "所有键均有效。"
    else:
        a,b,c = 8+k,2,12
        stem = f"二分类，TP={a}，FP={b}，FN={c}。"
        if variant:
            stem = f"预测正类中{a}个正确、{b}个错误，漏报{c}个正例。"
        if level:
            stem += "将一个漏报修正为真正例。"
            a,c = a+1,c-1
        if level==2:
            stem += "另合并一批 TP=3、FP=2、FN=1 的结果，按汇总计数计算。"
            a,b,c = a+3,b+2,c+1
        p,r = a/(a+b),a/(a+c)
        value,other,hint = {"精确率":(p,r,"分母只看预测为正的样本。"),"召回率":(r,p,"分母只看实际为正的样本。"),"F1":(2*a/(2*a+b+c),None,"先核对 TP、FP、FN，再写 F1 分母。")}[topic]
        task,answer,trap = f"求{topic}。",[value],[] if other is None else [other]
    return dict(question=LEVELS[level]+"题｜"+stem+task+("请保留至少三位小数或写精确值。" if any(not float(a).is_integer() for a in answer) else ""),answer=answer,trap=trap,hint=hint,level=level,topic=topic,hints=0)


def parse(text,size):
    s = text.strip().lower().rstrip("。").replace("，",",").replace("＝","=")
    s = re.sub(r"^(我的)?(答案是|答案为|我认为是|答案[:：])","",s).strip()
    if len(s)>120:
        return None
    def convert(m):
        digits = "零一二三四五六七八九"
        part = m[0]
        if len(part)==1 and part!="十":
            return str(digits.index(part))
        if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?",part):
            a,b = part.split("十")
            return str(10*(digits.index(a) if a else 1)+digits.index(b))
        return part
    if not re.search("[0-9]",s):
        s = re.sub("[零一二三四五六七八九十百千万]+",convert,s)
    if size==2:
        s = s.removeprefix("分别是").replace("和",",")
        names = re.fullmatch(r"(tf|df)\s*=\s*(\d+)[,\s、]+(tf|df)\s*=\s*(\d+)",s)
        if names and names[1]!=names[3]:
            s = names[2]+","+names[4] if names[1]=="tf" else names[4]+","+names[2]
    fields = re.split(r"[,、\s]+",s)
    if len(fields)!=size or any(not re.fullmatch(r"-?\d+(?:\.\d+|/\d+)?%?",x) for x in fields):
        return None
    try:
        return [float(Fraction(x.rstrip("%")))/(100 if x.endswith("%") else 1) for x in fields]
    except (ValueError,ZeroDivisionError,OverflowError):
        return None


def match(x,y):
    return len(x)==len(y) and all(abs(a-b)<=(0 if float(b).is_integer() else .00051) for a,b in zip(x,y))
