import re

from .util import intact_text, normalize, one_line, plain


TASKS = ("explain", "quiz", "hint", "diagnose", "assess", "feedback", "adapt")
TASK_FOCUS = dict(zip(TASKS, ("understand", "apply", "apply", "analyze", "evaluate", "evaluate", "evaluate")))
LEVELS = ("basic", "intermediate", "advanced")
STATE_FIELDS = ("mastered", "unmastered", "unassessed", "misconceptions", "recent_performance")
DIMENSIONS = ("correctness", "grounding", "student_fit", "instruction_following", "teaching_strategy", "feedback_quality", "difficulty_fit")
SCENE_CHECKS = ("visible_request_aligned", "learner_evidence_valid", "reference_usable", "difficulty_aligned")
EXERCISE_CHECKS = ("new_exercise", "complete_and_solvable", "grounds_adjustment", "all_answers_withheld")
EVIDENCE_TASKS = ("diagnose", "assess", "feedback", "adapt")
STRATEGIES = ("direct", "example", "guided_hint", "worked_steps", "diagnostic", "retrieval_practice", "mixed")
DEFECTS = ("answer_leakage", "over_explanation", "difficulty_mismatch", "weak_diagnosis", "generic_feedback", "poor_scaffolding", "other")


class InvalidOutput(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidOutput(message)


def strings(value, cap=6, limit=240):
    return isinstance(value, list) and len(value) <= cap and all(plain(item, limit) for item in value)


def rejected(obj):
    if obj.get("usable") is False:
        require(plain(obj.get("reason"), 480), "rejected item needs a reason")
        return True
    require(obj.get("usable") is True, "missing usable flag")
    return False


def annotation(obj, content, spans=None):
    if rejected(obj):
        return obj
    require(plain(obj.get("knowledge_point"), 100), "knowledge_point")
    require(obj.get("difficulty") in LEVELS, "difficulty")
    for key in ("learning_objectives", "misconceptions", "assessment_criteria", "prerequisites"):
        require(strings(obj.get(key)), key)
    for key in ("learning_objectives", "assessment_criteria"):
        require(obj[key], key + " is empty")
    if spans is not None:
        ids = obj.get("evidence_span_ids")
        require(isinstance(ids, list) and 1 <= len(ids) <= 6 and all(type(i) is int and 1 <= i <= len(spans) for i in ids), "invalid evidence span IDs")
        require(len(set(ids)) == len(ids), "repeat evidence span IDs")
        obj = dict(obj, evidence=[spans[i-1] for i in ids])
    require(strings(obj.get("evidence")) and obj["evidence"], "invalid evidence")
    source = one_line(content)
    require(all(len(one_line(x)) >= 12 and one_line(x) in source for x in obj["evidence"]), "evidence must be verbatim")
    return obj


def validate_state(obj):
    require(isinstance(obj, dict) and all(strings(obj.get(key)) for key in STATE_FIELDS), "invalid learning state")
    statuses = [{normalize(item) for item in obj[key]} for key in ("mastered", "unmastered", "unassessed")]
    require(not any(a & b for i, a in enumerate(statuses) for b in statuses[i+1:]), "inconsistent mastery states")


def scenario(obj, plan):
    if rejected(obj):
        return obj
    for key, bound in (("background", 240), ("teaching_goal", 350), ("reference", 2400), ("difficulty_rationale", 400), ("constraints", 280)):
        require(plain(obj.get(key), bound), key)
    require(obj.get("student_level") == plan["student_level"], "student level changed")
    require(obj.get("difficulty") == plan["difficulty"], "difficulty changed")
    require(obj.get("task") == plan["task"], "task changed")
    validate_state(obj.get("initial_state"))
    validate_state(obj.get("current_state"))
    messages = obj.get("history")
    require(isinstance(messages, list) and (len(messages) in (3, 5) if plan["multiturn"] else len(messages) == 1), "invalid history length")
    for i, msg in enumerate(messages):
        require(isinstance(msg, dict) and msg.get("role") == ("user" if i % 2 == 0 else "assistant") and plain(msg.get("content"), 1800), "invalid history message")
    evidence = obj.get("student_evidence")
    require(isinstance(evidence, str) and len(evidence) <= 500, "student_evidence must be a string")
    must_have = plan["task"] in EVIDENCE_TASKS
    visible = [one_line(msg["content"]) for msg in messages if msg["role"] == "user"]
    if evidence.strip() or must_have:
        require(len(one_line(evidence)) >= 6 and any(one_line(evidence) in line for line in visible), "evidence must quote an observable user turn")
    require(obj.get("task_focus") in ("understand", "apply", "analyze", "evaluate"), "invalid task focus")
    return obj


def assemble_scenario(obj, plan, request, goal, calculation=None):
    if rejected(obj):
        return obj
    context = obj.get("latest_user_context")
    require(plain(context, 1200), "latest student context")
    work = obj.get("latest_student_work", "")
    if not isinstance(work, str):
        raise InvalidOutput("latest student work must be text")
    work = work.strip()
    needed = plan["task"] in EVIDENCE_TASKS
    if needed:
        require(6 <= len(one_line(work)) <= 430, "latest student work is missing or too long")
    if not needed and not plain(work, 430):
        work = ""
    history = []
    if plan["multiturn"]:
        for key, role in (("earlier_user", "user"), ("earlier_teacher", "assistant")):
            require(plain(obj.get(key), 900), key)
            history.append({"role": role, "content": obj[key].strip()})
    final = context.strip()
    while final.endswith(request):
        final = final[:-len(request)].rstrip()
    if plan["task"] == "quiz":
        final = re.sub(r"请(?:根据我(?:目前|现在)?的水平|按我(?:目前|现在)?的水平)出一道新题(?:[，。]只给题干和一个提示，先别给答案)?[。！]?$", "", final).rstrip()
        if final.endswith(("，", ",")):
            final = final[:-1] + "。"
    require(plain(final, 1200), "missing context after removing duplicate request")
    counts = calculation["counts_text"] if calculation else ""
    if counts and one_line(counts) not in one_line(final + " " + work):
        final += "\n\n目前可用的统计量是 " + counts + "。"
    if work and one_line(work) not in one_line(final):
        final += "\n\n" + work
    if counts:
        require(calculation["metric"].casefold() in (final + " " + request).casefold(), "calculation metric missing")
    history.append({"role": "user", "content": final + "\n\n" + request})
    scene = {key: obj.get(key) for key in ("background", "initial_state", "current_state", "difficulty_rationale", "reference")}
    scene.update({key: plan[key] for key in ("student_level", "task", "difficulty")})
    scene.update(usable=True, history=history, teaching_goal=goal, constraints=request, learner_request=request, student_evidence=work,
                 task_focus=TASK_FOCUS[plan["task"]])
    return scenario(scene, plan)


def scene_review(obj):
    for key in SCENE_CHECKS:
        require(type(obj.get(key)) is bool, key)
    require(plain(obj.get("reason"), 500), "scenario review reason")
    return obj


def exercise_review(obj):
    for key in EXERCISE_CHECKS:
        require(type(obj.get(key)) is bool, key)
    require(plain(obj.get("reason"), 500), "exercise review reason")
    return obj


def answer(obj, require_solution=False):
    if obj.get("strategy") in ("quiz", "exercise"):
        obj = dict(obj, strategy="retrieval_practice")
    require(plain(obj.get("response"), 6500), "response missing, oversized or contains damaged escapes")
    require(obj.get("strategy") in STRATEGIES, "invalid strategy")
    for key in ("teaching_move", "private_solution", "alternate_move"):
        if key in obj:
            require(intact_text(obj[key]) and len(obj[key]) <= 2200, key + " missing, oversized or contains damaged escapes")
    if require_solution:
        require(plain(obj.get("private_solution"), 2200), "missing evaluator-only solution")
    return obj


def judge(obj, check_spoilers=False):
    for key in ("correct", "grounded", "follows", "fixable"):
        require(type(obj.get(key)) is bool, key)
    require(type(obj.get("score")) is int and 1 <= obj["score"] <= 10, "invalid score")
    dims = obj.get("dimensions")
    require(isinstance(dims, dict) and set(dims) == set(DIMENSIONS), "missing rubric dimension")
    if type(dims["grounding"]) is bool:
        obj = dict(obj, dimensions=dict(dims, grounding=2 if dims["grounding"] else 0))
        dims = obj["dimensions"]
    require(all((key == "feedback_quality" and value is None) or (type(value) is int and 0 <= value <= 2) for key, value in dims.items()), "rubric score outside 0–2")
    require(type(obj.get("redundancy")) is int and 0 <= obj["redundancy"] <= 3, "invalid redundancy")
    require(obj.get("defect") in (*DEFECTS, "none"), "invalid defect")
    require(plain(obj.get("reason"), 540), "missing score reason")
    if check_spoilers:
        require(type(obj.get("withholds_solution")) is bool, "missing explicit solution disclosure check")
        if not obj["withholds_solution"]:
            obj = dict(obj, follows=False, fixable=True, score=min(obj["score"], 5),
                       dimensions=dict(obj["dimensions"], instruction_following=0), defect="answer_leakage")
    return obj


def decision(obj):
    require(obj.get("preference") in ("A", "B", "tie"), "invalid preference label")
    require(obj.get("defect") in (*DEFECTS, "none"), "invalid defect")
    require(type(obj.get("clear")) is bool and plain(obj.get("reason"), 500), "invalid pair rationale")
    require(type(obj.get("both_factually_correct")) is bool, "missing pair factual check")
    require((obj["preference"] == "tie" and not obj["clear"] and obj["defect"] == "none") or
            (obj["preference"] != "tie" and obj["clear"] and obj["defect"] != "none"), "inconsistent pair verdict")
    return obj


def targeted_decision(obj, operator):
    flags = obj.get("criterion")
    require(isinstance(flags, dict) and set(flags) == {"A", "B"} and all(type(val) is bool for val in flags.values()),
            "missing per-response criterion checks")
    difference = flags["A"] != flags["B"]
    expected = ("A" if flags["A"] else "B") if difference else "tie"
    return decision(dict(obj, preference=expected, clear=difference, defect=operator if difference else "none"))


def strong(judgment, threshold):
    return (
        judgment["correct"] and judgment["grounded"] and judgment["follows"]
        and judgment["score"] >= threshold
        and judgment["dimensions"]["correctness"] == 2
        and judgment["dimensions"]["grounding"] >= 1
        and judgment["dimensions"]["instruction_following"] == 2
        and all(judgment["dimensions"][name] >= 1 for name in ("student_fit", "teaching_strategy", "difficulty_fit"))
    )
