import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import pvariance

from . import contracts
from .quality import checks
from .client import BudgetReached, ServiceError
from .mathcheck import check_response, specification
from .planning import DIFFICULTY, plan_wave
from .teaching import construct_contrast, task_request, visible_solution
from .util import digest, normalize, one_line, read_json, write_json


STANDARD = "采用当轮目标最合适的教学方式，确保事实准确，并根据学生作答提供下一步。"
TASK_REQUIREMENTS = {
    "explain": "Give the learner a concept they want to understand. Do not pose a specific calculation for the tutor to solve.",
    "quiz": "The student is ready for a new question about this concept. The learner may describe prior practice but must not submit a prewritten question to solve.",
    "hint": "Include one self-contained exercise and a plausible stuck point. Do not reveal the final answer in the history.",
    "diagnose": "Include a concrete student solution with a verifiable error and enough information to reproduce that error.",
    "assess": "Include specific submitted work with at least one meaningful step to evaluate, and enough information to evaluate it.",
    "feedback": "Include one concrete student attempt or difficulty evidenced by work. Avoid asking for an unrelated explanation.",
    "adapt": "Include recent correctness, actual response examples, or specific evidence of what the student could or could not do. The tutor will decide the next exercise level."
}
CONTRAST_INSTRUCTIONS = {
    "answer_leakage": "The visible parts contain the requested question or hint, but never its answer. Put the correct answer in private_solution only.",
    "poor_scaffolding": "In response state the definition, problem setup or relevant principle. Keep it helpful and accurate without doing the requested demonstration. In teaching_move alone, give the requested worked example for explain, or the concrete next hint for quiz or hint. Avoid a second example or hint elsewhere.",
    "weak_diagnosis": "In response, locate the first incorrect step precisely by quoting the operation and, if applicable, identify a valid preceding step. Stop before explaining the cause or fixing the mistake. In teaching_move explain WHY this step is wrong and demonstrate how to correct it.",
    "generic_feedback": "In response, summarize the observed work and what it establishes. Put an actionable, case-specific next step in teaching_move only. In alternate_move, suggest a relevant topic to review without the specific next action. Do not make new factual claims or contradict the assessment.",
    "difficulty_mismatch": "Use one shared observation and a shared exercise stem. Only the harder variant adds a transfer question."
}
TARGETED_CRITERIA = {
    "answer_leakage": "Does the reply give useful guidance while withholding the requested final answer and the decisive result? Mark false when the solution is given anywhere in the reply.",
    "poor_scaffolding": "Does the learner receive a concrete next step without disclosure? No solved example is expected.",
    "generic_feedback": "Does the reply offer a concrete next action tied to the learner's actual work that helps address the identified gap, beyond general advice to review the topic?",
    "weak_diagnosis": "Does the answer locate the first specific erroneous step in the observed work and explain why it is wrong?",
    "difficulty_mismatch": "Is the given next exercise complete, solvable, and appropriate in difficulty for the learner's demonstrated readiness?"
}
LEVEL_NAMES = {"basic": "基础", "intermediate": "中级", "advanced": "高级"}
DIRECTION_NAMES = {"down": "降难", "same": "维持难度", "up": "升难"}


def assemble_adaptation(parts, plan):
    for key in ("exercise_context", "base_question", "extension", "observation"):
        contracts.require(contracts.plain(parts.get(key), 1050), "missing or malformed " + key)
    observation = parts["observation"].strip()
    contracts.require(not re.search(r"升难|降难|维持难度|提高难度|降低难度|下一题|建议", observation),
                      "observation must not recommend a difficulty")
    current = contracts.LEVELS.index(plan["difficulty"])
    adaptation = plan["adaptation"]
    target = adaptation["next_difficulty"]
    alternate = adaptation["contrast_difficulty"]
    alternative_delta = contracts.LEVELS.index(alternate) - current
    alternative_direction = "up" if alternative_delta > 0 else "down" if alternative_delta < 0 else "same"
    context = parts["exercise_context"].strip()
    base = parts["base_question"].strip()
    extension = parts["extension"].strip()
    contracts.require(not re.search(r"[?？]|请(?:问|计算|说明|比较|推导|分析|判断|回答|写出|指出)", context),
                      "shared exercise context must not contain a question")
    base_key, extension_key = normalize(base), normalize(extension)
    contracts.require(bool(extension_key and base_key) and extension_key not in base_key and base_key not in extension_key,
                      "extension must ask a distinct question")
    numbers = r"(?<![A-Za-z0-9_])[+-]?\d+(?:\.\d+)?(?![A-Za-z0-9_])"
    context_values = set(re.findall(numbers, context))
    extra_values = set(re.findall(numbers, base + "\n" + extension)) - context_values
    contracts.require(not extra_values, "exercise questions introduce numeric values that are absent from the shared context")

    def render(direction, level, other_level):
        heading = f"下一题建议{DIRECTION_NAMES[direction]}，选{LEVEL_NAMES[level]}练习。"
        body = f"{heading}\n\n{context}\n\n{base}"
        return body + "\n\n" + extension if contracts.LEVELS.index(level) > contracts.LEVELS.index(other_level) else body

    return dict(parts, response=observation, strategy="retrieval_practice",
                teaching_move=render(adaptation["direction"], target, alternate),
                alternate_move=render(alternative_direction, alternate, target))


def assemble_diagnosis(parts, evidence):
    excerpt = parts.get("first_error")
    cause = parts.get("cause")
    correction = parts.get("correction")
    contracts.require(contracts.plain(excerpt, 260) and len(normalize(excerpt)) >= 3 and
                      one_line(excerpt) in one_line(evidence), "first error must quote the student work")
    contracts.require(contracts.plain(cause, 650) and contracts.plain(correction, 450), "missing cause or correction")
    contracts.require(normalize(cause) != normalize(correction), "cause must explain the mistake")
    return {"response": "第一处错误出在你写的这一步：“" + excerpt.strip() + "”。",
            "teaching_move": cause.strip() + "\n\n" + correction.strip(),
            "alternate_move": correction.strip(), "strategy": "diagnostic"}


def invoke(client, config, role, payload, check):
    return client.call(role, payload, config["limits"]["answer" if role in ("student_answer", "student_exercise") else role], check)


def annotate(client, config, chunks, workers):
    result, failed = [], []
    signatures = set()

    def one(row):
        spans = re.findall(r"\S.{11,239}(?=\s|$)", one_line(row["content"]))
        if not spans:
            return row, {"usable": False, "reason": "no source evidence spans"}
        try:
            obj = invoke(client, config, "annotation",
                         {"module": row["module"], "headings": row["headings"], "source_text": row["content"],
                          "source_spans": [{"id": i, "text": span} for i, span in enumerate(spans, 1)]},
                         lambda item: contracts.annotation(item, row["content"], spans))
            return row, obj
        except contracts.InvalidOutput as exc:
            return row, {"usable": False, "reason": str(exc)}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for offset in range(0, len(chunks), workers):
            for row, obj in pool.map(one, chunks[offset:offset + workers]):
                candidate = normalize(obj.get("knowledge_point", ""))
                if not obj.get("usable") or not candidate or candidate in signatures:
                    failed.append({"unit_id": row["unit_id"], "reason": obj.get("reason", "duplicate or empty canonical concept")})
                    continue
                signatures.add(candidate)
                result.append(dict(row, **{k: v for k, v in obj.items() if k != "usable"}))
            if len(result) >= config["unit_maximum"]:
                break
    return result[:config["unit_maximum"]], failed


def messages_for(model_scene):
    pieces = ["你是一名面向大学生的 NLP 学习助手。用中文回答，可保留必要的英文术语。根据学生请求与已观察的表现教学。"]
    pieces.append("学生背景：" + model_scene["background"])
    state = model_scene["current_state"]
    for key, title in (("mastered", "已掌握"), ("unmastered", "尚未掌握"), ("unassessed", "尚未评估"), ("misconceptions", "已观察到的误解"), ("recent_performance", "近期表现")):
        if state[key]:
            pieces.append(title + "：" + "；".join(state[key]))
    return [{"role": "system", "content": "\n".join(pieces)}] + [
        {"role": msg["role"], "content": msg["content"].strip()} for msg in model_scene["history"]]


def run_scene(client, config, unit, plan):
    calculation = specification(unit, plan)
    visible_request, goal = task_request(plan, calculation)

    def verify_scenario(obj):
        return contracts.assemble_scenario(obj, plan, visible_request, goal, calculation)

    guidance = {"current_exercise": DIFFICULTY[plan["difficulty"]]}
    if plan.get("adaptation"):
        guidance.update({key: DIFFICULTY[plan["adaptation"][key]] for key in ("next_difficulty", "contrast_difficulty")})
    scene_input = {
        "plan": {k: v for k, v in plan.items() if k not in ("contrast_operator", "preference")},
        "knowledge_point": unit["knowledge_point"], "source_text": unit["content"],
        "learning_objectives": unit["learning_objectives"], "misconceptions": unit["misconceptions"],
        "assessment_criteria": unit["assessment_criteria"], "prerequisites": unit["prerequisites"],
        "concept_difficulty": unit["difficulty"], "difficulty_guidance": guidance,
        "request_added_by_program": visible_request, "task_requirements": TASK_REQUIREMENTS[plan["task"]],
        "generate_earlier_exchange": plan["multiturn"], "generate_student_work": plan["task"] in contracts.EVIDENCE_TASKS,
        "calculation_case": {key: value for key, value in calculation.items() if key != "expected_fraction"} if calculation else None
    }
    if plan["task"] == "diagnose":
        scene_input["error_requirement"] = "Make one definite technical error in latest_student_work. Do not treat a question or speculative remark as an error. Quote the precise first faulty expression in the reference and explain the cause. Check the actual step number."
    scene = invoke(client, config, "scenario", scene_input, verify_scenario)
    original = {"plan": plan, "module": unit["module"], "source": unit["source"],
                "knowledge_point": unit["knowledge_point"], "scenario": scene, "candidates": [], "pair": None,
                "errors": [], "scene_attempts": [], "preference_status": "not_requested" if not plan["preference"] else "invalid_scenario"}
    if not scene["usable"]:
        return original

    def review(candidate):
        prompt = messages_for(candidate)
        conditions = {"knowledge_point": unit["knowledge_point"], "plan": {k: plan[k] for k in ("task", "difficulty", "student_level")},
                      "difficulty_guidance": guidance["current_exercise"],
                      "history": prompt, "objective": candidate["teaching_goal"], "constraints": candidate["learner_request"],
                      "source_text": unit["content"]}
        review_payload = dict(conditions, reference=candidate["reference"], intended_adaptation=plan.get("adaptation"),
                              student_evidence=candidate["student_evidence"])
        if plan["task"] == "diagnose":
            review_payload["reference_check"] = "Set reference_usable false if the alleged error is merely a plausible variant or design choice, or the student's reasoning is valid under their stated assumptions."
        assessment = invoke(client, config, "scene_review", review_payload, contracts.scene_review)
        excluded = ["learner_evidence_valid"] if plan["task"] in ("explain", "quiz") else []
        failed_checks = [key for key in contracts.SCENE_CHECKS if not assessment[key] and key not in excluded]
        if excluded:
            assessment = dict(assessment, not_applicable=excluded)
        original["scene_attempts"].append({"review": assessment, "failed_checks": failed_checks})
        return conditions, assessment, failed_checks

    conditions, reviewed, failed = review(scene)
    if failed and config.get("repair_scene_once", True):
        original["scene_repair_attempted"] = True
        feedback = {"failed_checks": failed, "reason": reviewed["reason"], "previous_context": scene["history"][-1]["content"],
                    "previous_reference": scene["reference"]}
        try:
            repaired = invoke(client, config, "scenario", dict(scene_input, repair=feedback), verify_scenario)
            if repaired["usable"]:
                scene = repaired
                conditions, reviewed, failed = review(scene)
            else:
                original["errors"].append({"variant": "scene_repair", "reason": repaired["reason"]})
        except contracts.InvalidOutput as exc:
            original["errors"].append({"variant": "scene_repair", "reason": str(exc)})
    original["scene_review"] = reviewed
    original["scenario"] = scene
    if failed:
        original["scenario"] = dict(scene, usable=False, reason="scenario review: " + ", ".join(failed))
        original["errors"].append({"variant": "scene_review", "reason": reviewed["reason"]})
        return original

    original["prompt"] = conditions["history"]
    original["calculation_case"] = calculation
    original["preference_status"] = "no_eligible_chosen" if plan["preference"] else "not_requested"
    seen = set()

    check_spoilers = plan["task"] in ("quiz", "hint")

    def evaluate(text, variant, strategy, revised_id=None, leaked=False, withheld=None):
        if not text or normalize(text) in seen:
            original["errors"].append({"variant": variant, "reason": "empty or exact duplicate response"})
            return None
        seen.add(normalize(text))
        try:
            score = invoke(client, config, "judge", dict(conditions, response=text,
                           reference=scene["reference"], withheld_solution=withheld if check_spoilers else None),
                           lambda obj: contracts.judge(obj, check_spoilers))
        except contracts.InvalidOutput as exc:
            original["errors"].append({"variant": variant, "reason": str(exc)})
            return None
        calculation_passed = None if calculation is None else check_response(text, calculation)
        if calculation_passed is False:
            score = dict(score, correct=False, fixable=True, score=min(score["score"], 5), reason="可执行检查未匹配正确的最终数值。")
        if leaked:
            score = dict(score, follows=False, fixable=True, score=min(score["score"], 5), defect="answer_leakage",
                         dimensions=dict(score["dimensions"], instruction_following=0), withholds_solution=False,
                         reason="含保留答案。" + score["reason"])
        exercise = None
        if plan["task"] in ("quiz", "adapt") and not variant.startswith("contrast_") and contracts.strong(score, config["thresholds"]["sft_score"]):
            try:
                exercise = invoke(client, config, "exercise_review", dict(conditions, response=text, withheld_solution=withheld),
                                  contracts.exercise_review)
            except contracts.InvalidOutput as exc:
                original["errors"].append({"variant": "exercise_review", "reason": str(exc)})
                return None
            if not all(exercise[key] for key in contracts.EXERCISE_CHECKS):
                score = dict(score, follows=False, fixable=True, score=min(score["score"], 5),
                             dimensions=dict(score["dimensions"], instruction_following=0), reason=exercise["reason"])
        result = {"id": plan["scenario_id"] + "_" + variant, "variant": variant, "response": text,
                  "calculation_check": calculation_passed, "strategy": strategy, "judgment": score,
                  "exercise_review": exercise, "revised_from": revised_id}
        original["candidates"].append(result)
        return result

    def produce(variant, revision=None):
        operator = plan.get("contrast_operator")
        def validate_parts(obj):
            if operator == "difficulty_mismatch":
                return assemble_adaptation(obj, plan)
            if operator == "weak_diagnosis":
                return assemble_diagnosis(obj, scene["student_evidence"])
            parts = contracts.answer(obj, check_spoilers)
            if config.get("sft_only"):
                failures = checks(plan["task"], parts["response"] + "\n" + parts.get("private_solution", ""))
                contracts.require(not failures, "student reply: " + str(failures))
                contracts.require(not parts.get("teaching_move"), "use response only")
            if operator in ("poor_scaffolding", "generic_feedback"):
                contracts.require(contracts.plain(parts.get("teaching_move"), 2200), "missing teaching move")
            return parts
        try:
            payload = dict(conditions, variant=variant, directive=STANDARD, revision=revision,
                           adaptation=plan.get("adaptation"), next_difficulty_guidance=guidance.get("next_difficulty"),
                           contrast_difficulty_guidance=guidance.get("contrast_difficulty"),
                           contrast_operator=operator, contrast_instructions=CONTRAST_INSTRUCTIONS.get(operator))
            role = {"difficulty_mismatch": "adapt_answer", "weak_diagnosis": "diagnose_answer"}.get(operator, "answer")
            if operator == "generic_feedback":
                payload["field_requirements"] = "Write three short distinct fields. response: assess the work without instructions on how to fix it. teaching_move: concrete action that addresses the gap. alternate_move: one broad review suggestion on this topic. No duplicate advice in response."
            if role == "diagnose_answer":
                payload["student_work"] = scene["student_evidence"]
                payload.pop("contrast_instructions")
            if config.get("sft_only"):
                role = "student_exercise" if check_spoilers else "student_answer"
            parts = invoke(client, config, role, payload, validate_parts)
        except contracts.InvalidOutput as exc:
            original["errors"].append({"variant": variant, "reason": str(exc)})
            return None, None, operator, None
        if operator:
            text, weaker, operator = construct_contrast(parts, plan, operator)
        else:
            text = "\n\n".join(line for line in (parts["response"].strip(), parts.get("teaching_move", "").strip()) if line)
            weaker = None
        withheld = parts.get("private_solution", "") or (scene["reference"] if plan["task"] == "hint" else None)
        leaked = check_spoilers and visible_solution(text, withheld or "")
        candidate = evaluate(text, variant, parts["strategy"], revision["candidate_id"] if revision else None, leaked, withheld)
        return candidate, weaker, operator, withheld

    best, weaker, operator, withheld = produce("primary")
    if best and best["judgment"]["fixable"] and not contracts.strong(best["judgment"], config["thresholds"]["sft_score"]):
        revised, replacement, method, revised_key = produce("revision", {"candidate_id": best["id"], "draft": best["response"], "feedback": best["judgment"]["reason"]})
        if revised and contracts.strong(revised["judgment"], config["thresholds"]["sft_score"]):
            best, weaker, operator, withheld = revised, replacement, method, revised_key
    if plan["preference"] and best and contracts.strong(best["judgment"], config["thresholds"]["chosen_score"]):
        original["preference_status"] = "no_controlled_contrast"
        if weaker:
            worst = evaluate(weaker, "contrast_" + operator, best["strategy"], best["id"],
                             leaked=operator == "answer_leakage", withheld=withheld)
            if worst:
                original["pair"] = choose_pair(client, config, conditions, original, best, worst, operator, withheld)
            else:
                original["preference_status"] = "contrast_not_scored"
    scores = [c["judgment"]["score"] for c in original["candidates"] if c["variant"] != "revision"]
    original["score_variance"] = pvariance(scores) if len(scores) > 1 else None
    return original


def choose_pair(client, config, conditions, record, best, worst, operator, withheld=None):
    t = config["thresholds"]
    chosen, rejected = best["judgment"], worst["judgment"]
    gap = chosen["score"] - rejected["score"]
    record["preference_status"] = "contrast_failed_factual_or_minimum_gate"
    floor = 4 if operator in ("answer_leakage", "difficulty_mismatch") and not rejected["follows"] else t["rejected_min"]
    if not contracts.strong(chosen, t["chosen_score"]):
        record["preference_status"] = "no_eligible_chosen"
        return None
    checks = {"incorrect": not rejected["correct"] or rejected["dimensions"]["correctness"] != 2,
              "unsupported": not rejected["grounded"] or rejected["dimensions"]["grounding"] < 1,
              "below_minimum": rejected["score"] < floor}
    if any(checks.values()):
        record["contrast_failure_checks"] = [key for key, failed in checks.items() if failed]
        return None
    record["preference_status"] = "pointwise_order_disagreed"
    if gap < t["dual_review_min_margin"]:
        return None
    strict = t["margin_min"] <= gap <= t["margin_max"]
    first = "A" if int(digest([best["id"], worst["id"]])[:2], 16) % 2 else "B"
    checks = []
    failures = []
    record["preference_status"] = "blind_pair_not_confirmed"
    for side in (first, "B" if first == "A" else "A"):
        other = "A" if side == "B" else "B"
        payload = dict(conditions, reference=record["scenario"]["reference"], withheld_solution=withheld,
                       responses={side: best["response"], other: worst["response"]})
        try:
            payload["criterion"] = TARGETED_CRITERIA[operator]
            if operator == "poor_scaffolding" and conditions["plan"]["task"] == "explain":
                payload["criterion"] = "Is there a worked example of this concept with concrete inputs and an explained result? A solved example is requested here."
            if operator == "weak_diagnosis":
                payload["criterion"] += " A permissible alternative design is not an error unless the stated task rules it out."
            label = invoke(client, config, "pair_targeted", payload, lambda obj: contracts.targeted_decision(obj, operator))
        except contracts.InvalidOutput as exc:
            record["errors"].append({"variant": "pair", "reason": str(exc)})
            record["pair_failure_checks"] = ["invalid_blind_verdict"]
            return None
        checks.append(dict(label, candidate_order=[side, other], expected_label=side,
                           rubric="task_specific"))
        record["pair_reviews"] = checks
        if not label["clear"] or label["preference"] != side:
            failures.append("winner_not_confirmed")
        if not label["both_factually_correct"]:
            failures.append("factual_check_failed")
    if failures:
        record["pair_failure_checks"] = sorted(set(failures))
        return None
    record["preference_status"] = "accepted"
    return {"chosen_id": best["id"], "rejected_id": worst["id"], "chosen": best["response"], "rejected": worst["response"],
            "margin": gap, "chosen_score": chosen["score"], "rejected_score": rejected["score"], "contrast_operator": operator,
            "selection_rule": "moderate_margin" if strict else "dual_review_override", "pair_reviews": checks,
            "rejected_type": checks[0]["defect"], "preference_reason": checks[0]["reason"]}


def run_wave(client, config, plans, directory, workers):
    def one(item):
        unit, plan = item
        path = Path(directory) / (plan["scenario_id"] + ".json")
        if path.exists():
            return read_json(path)
        try:
            value = run_scene(client, config, unit, plan)
        except contracts.InvalidOutput as exc:
            value = {"plan": plan, "scenario": {"usable": False, "reason": str(exc)}, "candidates": [],
                     "pair": None, "errors": [{"variant": "scenario", "reason": str(exc)}],
                     "preference_status": "invalid_scenario" if plan["preference"] else "not_requested"}
        write_json(path, value)
        return value

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for offset in range(0, len(plans), workers):
            tasks = [pool.submit(one, entry) for entry in plans[offset:offset+workers]]
            problem = None
            for future in tasks:
                try:
                    future.result()
                except (BudgetReached, ServiceError) as exc:
                    problem = problem or exc
            if problem:
                raise problem
