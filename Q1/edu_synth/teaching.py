from .util import digest, normalize


REQUESTS = {
    "explain": (("能用我目前学过的内容讲一下这个概念，再举个小例子吗？", "能先用一个例子解释，再说说它为什么这样工作吗？"), "用适合当前学生的例子解释这个知识点。"),
    "quiz": (("请按我现在的水平出一道新题。只给题干和一个提示，先别给答案。", "我想自己做一道新题。你能给出题干和一个提示，把答案留到我作答以后吗？"), "出一道可解的新题，给一个提示，保留答案供后续核验。"),
    "hint": (("请只给我下一步的提示，先别给最终答案。", "我想继续自己推，能提醒我先查哪一步吗？别直接说答案。"), "给一个能立即使用的下一步提示，保留最终答案。"),
    "diagnose": (("请看我的作答，指出第一处有问题的步骤，并解释我为什么会弄错。", "你能根据我的解题过程，帮我找出错误从哪一步开始、原因是什么吗？"), "从作答证据定位具体错误并解释成因。"),
    "assess": (("请根据我的作答判断我会了什么、还缺什么，并说明判断依据。", "你能评一下我的解法吗？请指出正确的部分和还需要补充的地方，说明理由。"), "依据可见作答或解法评估学生表现。"),
    "feedback": (("请根据我刚才的作答，给我一条能马上执行的改进建议。", "我想知道下一步怎么练。请结合我刚写的过程给一条具体的改进建议。"), "给一个与学生当前作答直接相关、可执行的改进动作。"),
    "adapt": (("请根据我最近的作答表现，决定升难、降难还是维持，并给我一道相应的新题。", "下一题能根据我刚才的表现调整吗？请先说明为何要升难、降难或维持，再出题。"), "根据可见表现决定下一题难度并给出相应的新题。")
}

OPERATORS = {
    "explain": ("poor_scaffolding",),
    "quiz": ("answer_leakage", "poor_scaffolding"),
    "hint": ("answer_leakage", "poor_scaffolding"),
    "diagnose": ("weak_diagnosis",),
    "assess": ("generic_feedback",),
    "feedback": ("generic_feedback",),
    "adapt": ("difficulty_mismatch", "generic_feedback")
}

def choose_variant(choices, plan, label):
    seed = [plan["scenario_id"], label]
    return choices[int(digest(seed)[:8], 16) % len(choices)]


def task_request(plan, calculation=None):
    variants, goal = REQUESTS[plan["task"]]
    text = choose_variant(variants, plan, "learner_request")
    if plan["task"] == "explain" and plan.get("difficulty") == "advanced":
        text = "能用一个具体例子讲清原理，再改变其中一个条件，解释结果会怎样变化、为什么吗？"
        goal = "通过一个例子和条件变化说明原理及适用范围。"
    if calculation:
        text += " 请另起一行按“最终结果：数值”的格式写出正确的 " + calculation["metric"] + "。"
    return text, goal


def visible_solution(chosen, private):
    answer = normalize(private)
    if len(answer) >= 4 and answer in normalize(chosen):
        return True
    return bool(answer) and any(normalize(line.strip()).removeprefix(marker) == answer
                                for line in chosen.splitlines() for marker in ("答案", "最终答案", "最终结果")
                                if normalize(line.strip()).startswith(marker))


def construct_contrast(parts, plan, operator=None):
    core, move = parts["response"].strip(), parts.get("teaching_move", "").strip()
    chosen = "\n\n".join(text for text in (core, move) if text)
    private = parts.get("private_solution", "").strip()
    if operator is None:
        operator = choose_variant(OPERATORS[plan["task"]], plan, "contrast")
    if operator == "answer_leakage":
        weaker = (chosen + "\n\n答案：" + private) if normalize(private) and not visible_solution(chosen, private) else None
    elif operator in ("difficulty_mismatch", "generic_feedback", "weak_diagnosis"):
        alt = parts.get("alternate_move", "").strip()
        weaker = "\n\n".join(text for text in (core, alt) if text) if move and alt else None
    elif operator == "poor_scaffolding":
        weaker = core if move and core else None
    else:
        raise ValueError("Unknown contrast operator")
    if weaker and normalize(chosen) == normalize(weaker):
        weaker = None
    return chosen, weaker, operator
