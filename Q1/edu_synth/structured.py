import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from random import Random

from .__main__ import budget_type, exclusive
from .client import Ledger, LiveClient, provider_config
from .contracts import InvalidOutput
from .preference import export, verdict
from .quality import checks
from .util import digest, normalize, read_jsonl, write_json, write_jsonl

TOPICS = {
    "Laplace Smoothing": "加一平滑",
    "Sliding Window Sequence Construction": "滑动窗口预测",
    "Precision and Recall": "精确率",
    "Batch Matrix Multiplication": "批量矩阵乘法",
    "One-Dimensional Cross-Correlation": "一维互相关",
    "Max-Over-Time Pooling": "时间最大池化"
}
TASKS = {
    "explain": ("poor_scaffolding", "要求算例，另一份只复述原理。"),
    "quiz": ("answer_leakage", "要求暂缓公布答案，另一份直接给出结果。"),
    "hint": ("poor_scaffolding", "要求具体的第一步，另一份只有笼统的学习提示。"),
    "diagnose": ("weak_diagnosis", "另一份定位了错误步骤，但未解释错误成因。"),
    "feedback": ("generic_feedback", "另一份缺少针对这次作答的可执行练习。")
}


@dataclass(frozen=True)
class Case:
    stem: str
    principle: str
    hint: str
    answer: str
    solution: str
    correct_step: str
    wrong_step: str
    cause: str
    action: str


def build(topic, n):
    a, b, c = n + 3, n + 1, n + 4
    if topic == "加一平滑":
        total = a + b
        result = str(Fraction(1, total + 3))
        return Case(f"词表固定为{{猫,狗,鱼}}，训练计数依次为 {a}、{b}、0。加一平滑后 P(鱼) 是多少？",
                    "对词表里的每个词都加一次伪计数，再用调整后的总次数归一化。",
                    "先列出三个词各自加一后的计数，别漏掉从未出现的词。", result,
                    f"计数变为 {a+1}、{b+1}、1，合计 {total+3}，所以 P(鱼) = {result}。",
                    f"原始总数为 {total}", f"只给鱼加一，所以分母为 {total+1}",
                    "你只补了零频词，忽略了已出现的词也要得到相同的伪计数。",
                    "画三行计数表，每行都加一，再检查三项概率之和是否为 1。")
    if topic == "滑动窗口预测":
        t, w = a + c, b
        return Case(f"序列共 {t} 步，每次用连续 {w} 步预测紧接的下一步，步幅为 1，不填充。能构造多少个有标签的样本？",
                    "一个有效样本既要有完整的历史窗口，又要有紧随其后的真实标签。",
                    "先从编号 1 开始画出第一个完整窗口，再标出它要预测的位置。", str(t-w),
                    f"标签从第 {w+1} 步到第 {t} 步，合计 {t} − {w} = {t-w} 个。",
                    f"第一个标签在第 {w+1} 步", f"输入窗口有 {t-w+1} 个，所以都有标签",
                    "你把最后一个窗口也算进去了，它的下一步已经超出序列。",
                    "写下最后两个输入窗口的结束编号，在旁边填上标签编号，划掉超出序列的那一行。")
    if topic == "精确率":
        result = str(Fraction(a, a+b))
        return Case(f"识别正类时 TP={a}、FP={b}、FN={c}。正类精确率是多少？",
                    "精确率衡量模型预测为正的样本中有多大比例确实为正。",
                    "先圈出所有被预测为正类的样本类型，写出它们的计数之和。", result,
                    f"预测为正的共 {a}+{b}={a+b} 个，其中 {a} 个正确，精确率为 {result}。",
                    f"分子是 TP，即 {a}", f"分母用 TP+FN，即 {a+c}",
                    "你选了实际为正的集合，这是召回率的分母。漏报没有被预测为正。",
                    "画一个混淆矩阵，给预测为正的那一列涂色，核对漏报是否落在这一列。")
    if topic == "批量矩阵乘法":
        shape = (b,a,c)
        return Case(f"用 bmm 计算形状为 {(b,a,n)} 和 {(b,n,c)} 的两批矩阵的乘积，第一维为批次。输出形状是什么？",
                    "同一批次下的矩阵一一相乘，保留批次维、左矩阵行数和右矩阵列数。",
                    "先暂时遮住批次维，检查左矩阵的列数与右矩阵的行数是否一致。", str(shape),
                    f"单个乘积是 {a} 行 {c} 列，堆叠 {b} 个得到 {shape}。",
                    f"两个矩阵的内维都是 {n}", f"输出形状为 {(b,a,n)}",
                    "你保留了参与求和的内维。每一列输出对应右矩阵的一列，内维只决定每次点积的长度。",
                    "画出右矩阵，给每一列编号，再在输出矩阵中为每个编号画一列。")
    if topic == "一维互相关":
        value = 2*a+b
        return Case(f"输入 [{a}, {b}, {c}]，核为 [2, 1]，步幅 1，无填充、无偏置。一维互相关的第一个输出是多少？",
                    "互相关保持核的原始顺序，将窗口和核逐项相乘后求和。",
                    "先框住输入最左边两个数，把核按原顺序写在下方。", str(value),
                    f"首个窗口是 [{a}, {b}]，计算 {a} × 2 + {b} × 1 = {value}。",
                    f"第一个窗口为 [{a}, {b}]", "把核翻转为 [1, 2] 再相乘",
                    "你把数学卷积里的翻核操作带入了互相关，导致两个系数交换了位置。",
                    "把窗口和原核写成上下两行，分别算出每一列的乘积，再将两列相加。")
    if topic != "时间最大池化":
        raise ValueError(topic)
    return Case(f"两个通道的时间序列分别是 [{a}, {b}, 0] 和 [1, {c}, 2]。按通道顺序做时间最大池化，输出向量是什么？",
                "沿时间轴为每个通道独立取最大值，输出保留通道顺序。",
                "先单独看第一个通道，把它在三个时间步的值圈在同一组。", str([a,c]),
                f"第一通道最大值为 {a}，第二通道为 {c}，按顺序得到 {[a,c]}。",
                "每个通道都有三个时间步", "在每个时刻比较两个通道，再保留三个最大值",
                "你沿通道轴取了最大值，这样保留的是时间位置，题目要保留的是通道。",
                "把通道排成行、时间排成列，每行只圈一个最大值，核对结果个数与通道数是否一致。")


def verify(topic, n, case):
    a,b,c = n+3,n+1,n+4
    if topic == "加一平滑":
        tokens = list("猫"*a + "狗"*b + "猫狗鱼")
        expected = Fraction(tokens.count("鱼"),len(tokens))
    elif topic == "滑动窗口预测":
        seq = list(range(a+c))
        expected = len(list(zip(seq,seq[b:])))
    elif topic == "精确率":
        predictions = [True]*a+[False]*b
        expected = Fraction(sum(predictions),len(predictions))
    elif topic == "批量矩阵乘法":
        left = [[1]*n for _ in range(a)]
        right = [[1]*c for _ in range(n)]
        batch = [[[sum(x*y for x,y in zip(row,col)) for col in zip(*right)] for row in left] for _ in range(b)]
        expected = (len(batch),len(batch[0]),len(batch[0][0]))
    elif topic == "一维互相关":
        expected = sum(x*y for x,y in zip([a,b,c],[2,1]))
    elif topic == "时间最大池化":
        expected = list(map(max,[[a,b,0],[1,c,2]]))
    else:
        raise ValueError(topic)
    if str(expected)!=case.answer or case.answer not in case.solution or case!=build(topic,n):
        raise ValueError("Inconsistent exercise or solution")


def render(topic, task, case, style):
    q = case.stem
    messages = []
    if task == "explain":
        request = [f"能用一个小算例讲清{topic}的原理吗？",f"我在复习{topic}，想看原理和一步步的例子。"][style]
        good = case.principle + "\n" + q + "\n" + case.solution
        bad = case.principle + "你可以先记住这个规则，之后遇到具体题目再考虑如何应用。"
    elif task == "quiz":
        request = [f"给我出一道{topic}练习，只给题目和一个提示，等我回答再公布答案。",f"我想自测{topic}。请出一道题并给一点提示，答案先保密。"][style]
        good = q + "\n提示：" + case.hint
        bad = q + "\n提示：" + case.hint + "答案是 " + case.answer + "。"
    elif task == "hint":
        request = q + ["我卡在开头，只告诉我第一步具体怎么做，先别算出结果。","能针对这道题提示一个能动手做的步骤吗？先别告诉我答案。"][style]
        good = case.hint
        bad = ["先回顾一下这个知识点的基本原理，认真想一想该从哪里开始。","从题意出发，结合你学过的知识，试着找到适合这道题的解法。"][style]
    else:
        messages = [dict(role="user",content=f"我学过{topic}的定义了，能让我做一道练习吗？"),dict(role="assistant",content=q)]
        work = f"第一步，{case.correct_step}。第二步，{case.wrong_step}。"
        if task == "diagnose":
            request = work + "请找出第一处错误，解释我为什么会错，先别给完整解答。"
            lead = f"第一步是对的。问题出在第二步的“{case.wrong_step}”。"
            good = lead + case.cause
            bad = lead + "你已经完成了开头的分析，不过第二步的判断需要再检查一下。"
        elif task == "feedback":
            request = work + "请根据我的做法，给我一条现在就能照做的改进建议。"
            lead = f"你判断出“{case.correct_step}”是对的，第二步需要调整。"
            good = lead + case.action
            bad = lead + f"我建议你再巩固一下{topic}的相关知识，多练习这类题，逐渐提高熟练度。"
        else:
            raise ValueError(task)
    messages.append(dict(role="user",content=request))
    return messages, good, bad


def generate(units, seed):
    lookup = {u["knowledge_point"]:u for u in units}
    rng = Random(seed)
    groups, seen, records = {},set(),[]
    for name,topic in TOPICS.items():
        unit = lookup[name]
        split = unit["split"]
        if split not in ("train","validation","test") or groups.setdefault(unit["split_group"],split)!=split:
            raise ValueError("Split conflict")
        for task,n in zip(TASKS,rng.sample(range(2,14),len(TASKS))):
            case = build(topic,n)
            verify(topic,n,case)
            prompt,good,bad = render(topic,task,case,rng.randrange(2))
            sid = "scene_"+digest(prompt)[:20]
            if sid in seen or normalize(good)==normalize(bad) or checks(task,good) or checks(task,bad):
                raise ValueError("Invalid pair "+sid)
            seen.add(sid)
            defect,reason = TASKS[task]
            item = dict(scenario_id=sid,unit_id=unit["unit_id"],split_group=unit["split_group"],split=split,
                        task=task,defect=defect,prompt=prompt,chosen=good,source=unit["content"])
            records.append(dict(item=item,topic=topic,n=n,case=asdict(case),reason=reason,rejected=bad,
                                source_sha256=unit["source_sha256"],source=unit["source"],groups={}))
    return records


def compare(client,r):
    i = r["item"]
    votes = []
    try:
        for side in "AB":
            replies = {side:i["chosen"],"B" if side=="A" else "A":r["rejected"]}
            vote = client.call("compare",dict(dialogue=i["prompt"],replies=replies),400,verdict)
            votes.append(dict(vote,chosen_side=side))
    except InvalidOutput as exc:
        r["error"] = str(exc)
        return
    wins = all(v["winner"]==v["chosen_side"] for v in votes)
    agreed = all(v["defect"]==i["defect"] for v in votes)
    r["groups"]["C"] = dict(accepted=wins and agreed,consistent=wins,votes=votes,
                            assessment=dict(facts_ok=True,method="programmatic_answer_check_only"),rejected=r["rejected"])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--knowledge",type=Path,required=True)
    parser.add_argument("--run-dir",type=Path,required=True)
    parser.add_argument("--seed",type=int,default=2301)
    parser.add_argument("--ledger-file",type=Path)
    parser.add_argument("--budget",type=budget_type)
    args=parser.parse_args()
    if bool(args.ledger_file)!=bool(args.budget):
        parser.error("Provide both ledger and budget for blind comparison")
    root=args.run_dir.resolve()
    records=generate(read_jsonl(args.knowledge),args.seed)
    with exclusive(root):
        if (root/"summary.json").exists():
            raise ValueError("Choose a fresh output directory")
        report=dict(seed=args.seed,planned=len(records),numeric_checks=len(records),blind_review=False,
                    code=digest(Path(__file__).read_text()),knowledge=digest(read_jsonl(args.knowledge)))
        if args.ledger_file:
            ledger=Ledger(args.ledger_file.resolve(strict=True),args.budget,digest(str(root)))
            try:
                client=LiveClient(ledger,provider_config("dashscope-plus"))
                with ThreadPoolExecutor(max_workers=8) as workers:
                    list(workers.map(lambda r:compare(client,r),records))
                stats=export(records,root,"C")
                report.update(blind_review=True,errors=stats["errors"],model=client.models(),
                              both_prefer_chosen=stats["groups"]["C"]["consistent"],matched=stats["groups"]["C"]["accepted"],
                              categories=stats["groups"]["C"]["types"],
                              cost=round(sum(x["estimated_spend"] for x in ledger.stats(False)),8),
                              cumulative=round(sum(x["estimated_spend"] for x in ledger.stats()),8))
            finally:
                ledger.close()
        for split in ("train","validation","test"):
            items=[r["item"] for r in records if r["item"]["split"]==split]
            write_jsonl(root/"sft"/(split+".jsonl"),[dict(messages=i["prompt"]+[dict(role="assistant",content=i["chosen"])]) for i in items])
            write_jsonl(root/"metadata/sft"/(split+".jsonl"),[dict(row=j,**{k:i[k] for k in ("scenario_id","unit_id","split_group","task")}) for j,i in enumerate(items)])
        write_jsonl(root/"records.jsonl",records)
        write_json(root/"summary.json",report)
        print(report)


if __name__=="__main__":
    main()
