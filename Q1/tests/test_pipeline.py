import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from edu_synth import contracts
from edu_synth.__main__ import reuse_metadata
from edu_synth.client import BudgetReached, Ledger, LiveClient, ServiceError, provider_config
from edu_synth.corpus import collect, document_slices, split_units
from edu_synth.export import export_dataset, select_balanced
from edu_synth.mathcheck import check_response, specification
from edu_synth.mock import MockClient, fixture_units
from edu_synth.pipeline import annotate, assemble_adaptation, plan_wave, run_scene, run_wave
from edu_synth.planning import adaptation_for
from edu_synth.teaching import OPERATORS, construct_contrast, task_request, visible_solution
from edu_synth.util import ROOT, SimilarityIndex, read_json, read_jsonl, write_json, write_jsonl


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.config = read_json(ROOT / "config/project.json")

    def test_catalog_and_local_primers(self):
        with TemporaryDirectory() as tmp:
            chunks, missing = collect(ROOT / "config/sources.json", Path(tmp), False, 2)
        self.assertEqual(len(chunks), 6)
        self.assertTrue(missing)
        self.assertTrue(all(row["source"]["revision"] and row["source"]["license_url"] for row in chunks))

    def test_keep_math_and_code_together(self):
        marker = chr(96) * 3
        text = ("# Topic\n\n" + "definitions " * 46 + "\n\n" + marker +
                "python\n# not a heading\n\ndef f(x):\n    return x + 1\n" + marker +
                "\n\n$$\na^2\n\n+b^2\n$$\n\n" + "explanation " * 37)
        parts = list(document_slices(text, 760))
        self.assertTrue(any("# not a heading" in row[3] and "return x + 1" in row[3] for row in parts))
        self.assertTrue(any("a^2\n\n+b^2" in row[3] for row in parts))
        self.assertTrue(all(row[0] == ("Topic",) for row in parts))

    def test_group_sources_and_concepts_stay_together(self):
        units, _ = annotate(MockClient(), self.config, fixture_units(), 2)
        additional = dict(units[0], unit_id="new", group="new_group", knowledge_point=units[0]["knowledge_point"].upper())
        output = split_units(units + [additional], self.config["split_weights"], self.config["seed"])
        grouped = {row["unit_id"]: row["split"] for row in output}
        self.assertEqual(grouped["new"], grouped[units[0]["unit_id"]])
        self.assertEqual(set(grouped.values()), {"train", "validation", "test"})

    def test_near_duplicate_index(self):
        index = SimilarityIndex(0.8)
        index.add("one", "统计模型输出的正例数量并比较两个分类器的精确率")
        self.assertEqual(index.match("统计模型输出的正例数量，并比较两个分类器的精确率。"), "one")
        self.assertIsNone(index.match("BERT 的预训练目标是什么？"))

    def test_deterministic_metric_case(self):
        unit = {"group": "evaluation_metrics", "knowledge_point": "Precision and Recall"}
        plan = {"task": "assess", "difficulty": "basic", "scenario_id": "abc"}
        spec = specification(unit, plan)
        self.assertTrue(check_response("最终结果：" + spec["expected_fraction"], spec))
        self.assertFalse(check_response("最终结果：0", spec))
        self.assertFalse(check_response("最终结果：0。最终结果：1", spec))
        self.assertTrue(check_response("最终结果：75%", {"expected_fraction": "3/4"}))
        self.assertIsNone(specification(unit, dict(plan, task="hint")))

    def test_annotation_resolves_numbered_source_evidence(self):
        client = MockClient()
        row = fixture_units()[0]
        text = row["content"].split(". ")[0]
        obj = client.annotation({"source_text": row["content"], "headings": row["headings"]})
        obj["evidence"] = ["The model should not decide the text of the quote."]
        self.assertEqual(contracts.annotation(obj, row["content"], [text])["evidence"], [text])
        obj["evidence_span_ids"] = [2]
        with self.assertRaises(contracts.InvalidOutput):
            contracts.annotation(obj, row["content"], [text])

    def test_annotation_rejects_unsupported_evidence(self):
        client = MockClient()
        row = fixture_units()[0]
        obj = client.annotation({"source_text": row["content"], "headings": row["headings"]})
        obj["evidence"] = ["This phrase never appears in the original."]
        with self.assertRaises(contracts.InvalidOutput):
            contracts.annotation(obj, row["content"])


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.config = read_json(ROOT / "config/project.json")
        self.client = MockClient()
        units, _ = annotate(self.client, self.config, fixture_units(), 4)
        self.units = split_units(units, self.config["split_weights"], self.config["seed"])

    def test_planning_is_deterministic_and_balanced(self):
        plans = list(plan_wave(self.units, self.config, 80, 0))
        self.assertEqual(plans, list(plan_wave(self.units, self.config, 80, 0)))
        self.assertEqual(sum(row["multiturn"] for _, row in plans), 32)
        self.assertEqual(sum(row["preference"] for _, row in plans), 48)
        self.assertEqual(set(row["task"] for _, row in plans), set(contracts.TASKS))
        self.assertEqual(len({row["scenario_id"] for _, row in plans}), 80)

    def test_pilot_coverage_keeps_source_groups_and_matches_difficulty(self):
        plans = list(plan_wave(self.units, self.config, 56, 0, coverage=True))
        counts = Counter(row["split"] for _, row in plans)
        self.assertEqual(counts, {"train": 34, "validation": 11, "test": 11})
        for unit, row in plans:
            self.assertEqual((row["split"], row["split_group"]), (unit["split"], unit["split_group"]))
            self.assertEqual(row["difficulty"], row["student_level"])
            if row["preference"]:
                self.assertIn(row["contrast_operator"], OPERATORS[row["task"]])
        for split in counts:
            self.assertEqual({row["contrast_operator"] for _, row in plans if row["split"] == split and row["preference"]},
                             set(self.config["operator_weights"]))
        for level in contracts.LEVELS:
            for case in range(12):
                adapt = adaptation_for(level, case, [37, 0])
                movement = contracts.LEVELS.index(adapt["next_difficulty"]) - contracts.LEVELS.index(level)
                self.assertEqual(movement, {"same": 0, "up": 1, "down": -1}[adapt["direction"]])
                self.assertNotEqual(adapt["next_difficulty"], adapt["contrast_difficulty"])

    def test_later_batches_can_prioritize_a_missing_operator(self):
        weights = {"validation": {"difficulty_mismatch": 1}}
        plans = [plan for _, plan in plan_wave(self.units, self.config, 24, 100, {"validation": 1}, weights)]
        self.assertTrue(all(plan["split"] == "validation" for plan in plans))
        planned = [plan for plan in plans if plan["preference"]]
        self.assertEqual(len(planned), 14)
        self.assertTrue(all(p["task"] == "adapt" and p["contrast_operator"] == "difficulty_mismatch" for p in planned))
        self.assertEqual(sum(p["preference"] for _, p in plan_wave(self.units, self.config, 24, 100, preference_fraction=0)), 0)
        self.assertEqual(sum(p["preference"] for _, p in plan_wave(self.units, self.config, 24, 100, preference_fraction=1)), 24)

    def test_preference_export_reserves_space_for_multiple_operators(self):
        pool = []
        for operator in self.config["operator_weights"]:
            for i in range(10):
                task = next(task for task in OPERATORS if operator in OPERATORS[task])
                plan = {"scenario_id": f"{operator}_{i}", "task": task, "difficulty": "basic"}
                pool.append({"rank": 10 if operator == "generic_feedback" else 8, "record": {"plan": plan},
                             "item": {"contrast_operator": operator}})
        picked = select_balanced(pool, 10, self.config, "preference")
        self.assertEqual({r["item"]["contrast_operator"] for r in picked}, set(self.config["operator_weights"]))
        self.assertEqual(len({r["record"]["plan"]["scenario_id"] for r in picked}), 10)

    def test_observable_learner_work_is_required(self):
        unit, plan = next((unit, plan) for unit, plan in plan_wave(self.units, self.config, 80, 0) if plan["task"] == "diagnose")
        obj = self.client.scenario({"plan": plan, "knowledge_point": unit["knowledge_point"], "source_text": unit["content"]})
        obj["task_focus"] = "incorrect_model_output"
        request, goal = task_request(plan)
        for multi in (False, True):
            planned = dict(plan, multiturn=multi)
            assembled = contracts.assemble_scenario(obj, planned, request, goal)
            self.assertEqual([turn["role"] for turn in assembled["history"]], ["user", "assistant", "user"] if multi else ["user"])
            self.assertIn(obj["latest_student_work"], assembled["history"][-1]["content"])
            self.assertEqual(assembled["task_focus"], "analyze")
        obj["latest_student_work"] = ""
        with self.assertRaises(contracts.InvalidOutput):
            contracts.assemble_scenario(obj, plan, request, goal)

    def test_scenario_assembly_requires_reference(self):
        unit, plan = next(iter(plan_wave(self.units, self.config, 10, 0)))
        raw = self.client.scenario({"plan": plan, "knowledge_point": unit["knowledge_point"], "source_text": unit["content"]})
        raw.pop("reference")
        with self.assertRaisesRegex(contracts.InvalidOutput, "reference"):
            contracts.assemble_scenario(raw, plan, *task_request(plan))

    def test_independent_pair_verdict_is_required(self):
        unit, plan = next((unit, plan) for unit, plan in plan_wave(self.units, self.config, 24, 0)
                          if plan["contrast_operator"] == "answer_leakage")
        first = run_scene(self.client, self.config, unit, plan)
        self.assertIsNotNone(first["pair"])
        self.assertGreaterEqual(first["pair"]["margin"], 2)
        self.assertNotIn("reference", json.dumps(first["prompt"]))
        expected = first["pair"]["pair_reviews"]
        self.assertNotEqual(expected[0]["expected_label"], expected[1]["expected_label"])
        with patch.object(self.client, "pair_targeted", side_effect=[expected[0], expected[0]]) as review:
            second = run_scene(self.client, self.config, unit, plan)
        self.assertIsNone(second["pair"])
        self.assertEqual(second["preference_status"], "blind_pair_not_confirmed")
        self.assertEqual(review.call_count, 2)
        self.assertEqual(second["pair_failure_checks"], ["winner_not_confirmed"])

    def test_targeted_reviews_derive_defect_from_independent_checks(self):
        for operator in ("weak_diagnosis", "difficulty_mismatch"):
            unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["contrast_operator"] == operator)
            sample = run_scene(self.client, self.config, unit, plan)
            self.assertEqual(sample["pair"]["rejected_type"], operator)
            self.assertTrue(all(review["rubric"] == "task_specific" for review in sample["pair"]["pair_reviews"]))
            if operator == "difficulty_mismatch":
                self.assertNotIn("先检查", sample["pair"]["chosen"])
                self.assertNotIn("先检查", sample["pair"]["rejected"])
                self.assertIn("一个模型输出三个离散标签。", sample["pair"]["chosen"])
                self.assertIn("一个模型输出三个离散标签。", sample["pair"]["rejected"])
                self.assertIn("按当前讲解检查一条给定的判定依据。", sample["pair"]["chosen"])
                self.assertIn("按当前讲解检查一条给定的判定依据。", sample["pair"]["rejected"])
            with patch.object(self.client, "pair_targeted", return_value={
                "preference": "tie", "both_factually_correct": True, "criterion": {"A": True, "B": True}, "reason": "两篇都符合此标准。"
            }):
                result = run_scene(self.client, self.config, unit, plan)
            self.assertIsNone(result["pair"])
            self.assertIn("winner_not_confirmed", result["pair_failure_checks"])
            label = contracts.targeted_decision({"criterion": {"A": True, "B": False}, "both_factually_correct": True,
                                                 "reason": "A有作答证据。"}, operator)
            self.assertEqual(label["preference"], "A")
            with self.assertRaisesRegex(contracts.InvalidOutput, "criterion checks"):
                contracts.targeted_decision({"criterion": {"A": True}}, operator)

    def test_unneeded_submission_does_not_block_explain_or_quiz(self):
        for task in ("explain", "quiz"):
            unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["task"] == task)
            review = dict(self.client.scene_review({}), learner_evidence_valid=False)
            with patch.object(self.client, "scene_review", return_value=review):
                record = run_scene(self.client, self.config, unit, plan)
                self.assertTrue(record["scenario"]["usable"])
                self.assertEqual(record["scene_review"]["not_applicable"], ["learner_evidence_valid"])
            with patch.object(self.client, "scene_review", return_value=dict(review, reference_usable=False)):
                self.assertFalse(run_scene(self.client, self.config, unit, plan)["scenario"]["usable"])

    def test_shared_observation_does_not_recommend_conflicting_level(self):
        _, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["contrast_operator"] == "difficulty_mismatch")
        fields = self.client.adapt_answer(plan)
        parts = assemble_adaptation(fields, plan)
        chosen, rejected, _ = construct_contrast(parts, plan, "difficulty_mismatch")
        self.assertTrue(all(text.startswith(fields["observation"]) for text in (chosen, rejected)))
        with self.assertRaisesRegex(contracts.InvalidOutput, "observation"):
            assemble_adaptation(dict(fields, observation="下一题建议升难。"), plan)

    def test_weak_diagnosis_preserves_location_and_removes_cause(self):
        from edu_synth.pipeline import assemble_diagnosis
        raw = {"first_error": "分母是预测正例数", "cause": "召回率统计实际正例中被正确识别的比例。", "correction": "把分母改为 TP + FN。"}
        parts = assemble_diagnosis(raw, "我的分母是预测正例数。")
        chosen, rejected, _ = construct_contrast(parts, {}, "weak_diagnosis")
        for text in (chosen, rejected):
            self.assertIn(raw["first_error"], text)
            self.assertIn(raw["correction"], text)
        self.assertNotIn(raw["cause"], rejected)
        self.assertIn(raw["cause"], chosen)
        with self.assertRaisesRegex(contracts.InvalidOutput, "quote"):
            assemble_diagnosis(raw, "我知道精确率的定义。")

    def test_feedback_replacement_uses_specific_topic(self):
        parts = {"response": "你已经算对了分子。", "teaching_move": "列出所有实际正例，再数其中漏掉的样本。",
                 "alternate_move": "复习召回率的定义，多做练习。"}
        chosen, rejected, _ = construct_contrast(parts, {}, "generic_feedback")
        self.assertNotIn(parts["alternate_move"], chosen)
        self.assertTrue(rejected.endswith(parts["alternate_move"]))
        self.assertIsNone(construct_contrast(dict(parts, alternate_move=""), {}, "generic_feedback")[1])

    def test_pair_rejects_failed_facts_even_when_criterion_agrees(self):
        for operator in self.config["operator_weights"]:
            unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["contrast_operator"] == operator)
            original = self.client.pair_targeted
            with patch.object(self.client, "pair_targeted", side_effect=lambda data: dict(original(data), both_factually_correct=False)):
                result = run_scene(self.client, self.config, unit, plan)
            self.assertIsNone(result["pair"])
            self.assertIn("factual_check_failed", result["pair_failure_checks"])

    def test_contrast_fact_failure_and_low_score_are_reported_separately(self):
        unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["contrast_operator"] == "generic_feedback")
        original = self.client.judge
        def score(data):
            result = original(data)
            if "建议复习" in data["response"]:
                result["dimensions"]["grounding"] = 0
                result["score"] = 4
            return result
        with patch.object(self.client, "judge", side_effect=score):
            result = run_scene(self.client, self.config, unit, plan)
        self.assertIsNone(result["pair"])
        self.assertEqual(set(result["contrast_failure_checks"]), {"unsupported", "below_minimum"})

    def test_adaptation_blocks_extra_inputs_and_questions_in_the_shared_context(self):
        _, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 32, 0) if p["contrast_operator"] == "difficulty_mismatch")
        parts = self.client.adapt_answer({})
        with self.assertRaisesRegex(contracts.InvalidOutput, "context must not contain"):
            assemble_adaptation(dict(parts, exercise_context="请问哪些地方有问题？"), plan)
        with self.assertRaisesRegex(contracts.InvalidOutput, "numeric values"):
            assemble_adaptation(dict(parts, extension="改用 78 来检验该评估。"), plan)

    def test_repeated_exercise_cannot_be_exported_even_with_strong_pointwise_score(self):
        unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["task"] == "quiz")
        with patch.object(self.client, "exercise_review", return_value={
            "new_exercise": False, "complete_and_solvable": True, "grounds_adjustment": True, "all_answers_withheld": True, "reason": "与已有题目相同。"
        }):
            result = run_scene(self.client, self.config, unit, plan)
        self.assertFalse(result["pair"])
        self.assertFalse(any(contracts.strong(item["judgment"], 8) for item in result["candidates"]))

    def test_repeated_request_is_removed_from_quiz_context(self):
        unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["task"] == "quiz")
        raw = self.client.scenario({"plan": plan, "knowledge_point": unit["knowledge_point"], "source_text": unit["content"]})
        request, goal = task_request(plan)
        raw["latest_student_work"] = ""
        for suffix in (request, "请根据我的水平出一道新题，只给题干和一个提示，先别给答案。"):
            raw["latest_user_context"] = "我刚学完分类指标。" + suffix
            visible = contracts.assemble_scenario(raw, plan, request, goal)["history"][-1]["content"]
            self.assertEqual(visible, "我刚学完分类指标。\n\n" + request)

    def test_quiz_partial_disclosure_cannot_pass(self):
        unit, plan = next((u, p) for u, p in plan_wave(self.units, self.config, 40, 0) if p["task"] == "quiz")
        verdict = dict(self.client.exercise_review({}), all_answers_withheld=False, reason="提示回答了第三小问。")
        with patch.object(self.client, "exercise_review", return_value=verdict):
            row = run_scene(self.client, self.config, unit, plan)
        self.assertIsNone(row["pair"])
        self.assertFalse(any(contracts.strong(c["judgment"], 8) for c in row["candidates"]))

    def test_explicit_request_and_scene_gate(self):
        unit, plan = next((unit, row) for unit, row in plan_wave(self.units, self.config, 32, 0) if row["task"] == "adapt")
        result = run_scene(self.client, self.config, unit, plan)
        self.assertIn("升难", result["prompt"][-1]["content"])
        self.assertTrue(result["prompt"][-1]["content"].endswith(result["scenario"]["learner_request"]))
        review = dict(result["scene_review"], learner_evidence_valid=False, reason="作答未提供证据。")
        with patch.object(self.client, "scene_review", return_value=review), patch.object(self.client, "answer", side_effect=AssertionError):
            result = run_scene(self.client, self.config, unit, plan)
        self.assertFalse(result["scenario"]["usable"])
        self.assertFalse(result["candidates"])

    def test_scene_can_be_repaired_once_without_changing_plan(self):
        unit, plan = next(iter(plan_wave(self.units, self.config, 24, 0)))
        passed = self.client.scene_review({})
        failed = dict(passed, difficulty_aligned=False, reason="题目需要的先修知识尚未交代。")
        with patch.object(self.client, "scene_review", side_effect=[failed, passed]), patch.object(
                self.client, "scenario", wraps=self.client.scenario) as scenes:
            record = run_scene(self.client, self.config, unit, plan)
        self.assertTrue(record["scenario"]["usable"])
        self.assertTrue(record["scene_repair_attempted"])
        self.assertEqual(len(record["scene_attempts"]), 2)
        self.assertEqual(scenes.call_count, 2)
        self.assertEqual(scenes.call_args.args[0]["repair"]["failed_checks"], ["difficulty_aligned"])
        self.assertEqual(record["plan"], plan)

    def test_contrast_keeps_private_answer_only_in_rejected(self):
        parts = {"response": "查看候选位置。", "teaching_move": "先比较前两个位置的概率。",
                 "private_solution": "保留第二个候选位置"}
        chosen, rejected, operator = construct_contrast(parts, {"scenario_id": "sample", "task": "hint"}, "answer_leakage")
        self.assertEqual(operator, "answer_leakage")
        self.assertNotIn(parts["private_solution"], chosen)
        self.assertTrue(rejected.startswith(chosen))
        self.assertTrue(visible_solution(rejected, parts["private_solution"]))
        self.assertTrue(visible_solution("最终答案：1", "1"))
        self.assertFalse(visible_solution("先检查第 1 步。", "1"))

    def test_only_grounding_boolean_is_coerced(self):
        score = self.client.judge({"response": "固定示例", "plan": {"task": "assess"}})
        score["dimensions"]["grounding"] = True
        self.assertEqual(contracts.judge(score)["dimensions"]["grounding"], 2)
        score["dimensions"]["correctness"] = True
        with self.assertRaises(contracts.InvalidOutput):
            contracts.judge(score)

    def test_damaged_formula_escapes_are_rejected(self):
        for bad in ("\b" + "eta", "\f" + "rac", "\r" + "ight", "\t" + "heta"):
            with self.assertRaisesRegex(contracts.InvalidOutput, "damaged escapes"):
                contracts.answer({"response": bad, "strategy": "direct"})
        good = r"$\frac{\theta}{2}$" + "\n\tvalue = 2"
        self.assertEqual(contracts.answer({"response": good, "strategy": "direct"})["response"], good)

    def test_explicit_solution_disclosure_disqualifies_response(self):
        score = self.client.judge({"response": "固定示例", "plan": {"task": "assess"}})
        self.assertTrue(contracts.strong(contracts.judge(score, True), 8))
        self.assertFalse(contracts.strong(contracts.judge(dict(score, withholds_solution=False), True), 8))
        score.pop("withholds_solution")
        with self.assertRaisesRegex(contracts.InvalidOutput, "disclosure check"):
            contracts.judge(score, True)

    def test_strong_contrast_cannot_be_exported_as_sft(self):
        unit, plan = next((unit, plan) for unit, plan in plan_wave(self.units, self.config, 32, 0) if plan["preference"])
        record = run_scene(self.client, self.config, unit, plan)
        primary, contrast = record["candidates"]
        contrast["judgment"] = dict(deepcopy(primary["judgment"]), score=10)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            export_dataset([record], self.units, self.config, root, "mock", [])
            samples = read_jsonl(root / "sft" / (plan["split"] + ".jsonl"))
        self.assertEqual(samples[0]["messages"][-1]["content"], primary["response"])
        self.assertNotEqual(samples[0]["messages"][-1]["content"], contrast["response"])

    def test_reuse_knowledge_requires_same_manifest_and_group_split(self):
        metadata = {"mode": "live", "sources_file_hash": "same"}
        config = dict(self.config, unit_minimum=2)
        with TemporaryDirectory() as tmp:
            origin = Path(tmp) / "origin"
            destination = Path(tmp) / "target"
            write_json(origin / "run.json", metadata)
            write_jsonl(origin / "knowledge_units.jsonl", self.units)
            self.assertEqual(reuse_metadata(origin, destination, metadata, config)["units"], len(self.units))
            with self.assertRaisesRegex(ValueError, "manifest"):
                reuse_metadata(origin, destination, dict(metadata, sources_file_hash="different"), config)
            corrupt = deepcopy(self.units)
            corrupt[0]["split_group"] = "some_other_group"
            write_jsonl(origin / "knowledge_units.jsonl", corrupt)
            with self.assertRaisesRegex(ValueError, "split membership"):
                reuse_metadata(origin, destination, metadata, config)

    def test_wave_resumes_without_duplicate_calls(self):
        plans = list(plan_wave(self.units, self.config, 9, 0))
        with TemporaryDirectory() as tmp:
            run_wave(self.client, self.config, plans, tmp, 3)
            with patch.object(self.client, "call", side_effect=AssertionError):
                run_wave(self.client, self.config, plans, tmp, 2)
            self.assertEqual(len(list(Path(tmp).glob("scene_*.json"))), 9)

    def test_export_format_and_leakage(self):
        plans = list(plan_wave(self.units, self.config, 30, 0))
        records = [run_scene(self.client, self.config, unit, plan) for unit, plan in plans]
        train = next(row for row in records if row["plan"]["split"] == "train")
        later = next(row for row in records if row["plan"]["split"] == "test")
        later["prompt"] = train["prompt"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = export_dataset(records, self.units, self.config, root, "mock", [])
            self.assertEqual(report["drop_reasons"]["cross_split_duplicate"], 1)
            self.assertEqual(report["cross_split_group_conflicts"], 0)
            self.assertFalse(report["training_minimum_met"])
            sft = read_jsonl(root / "sft/train.jsonl")
            pairs = read_jsonl(root / "preference/train.jsonl")
            self.assertTrue(sft and pairs)
            self.assertEqual(set(sft[0]), {"messages"})
            self.assertEqual(sft[0]["messages"][-1]["role"], "assistant")
            self.assertEqual(set(pairs[0]), {"prompt", "chosen", "rejected"})
            self.assertEqual(pairs[0]["prompt"][-1]["role"], "user")
            self.assertNotEqual(pairs[0]["chosen"], pairs[0]["rejected"])
            self.assertIn("preference_reason", read_jsonl(root / "metadata/preference/train.jsonl")[0])

    def test_demo_cli_and_audit(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for args in (["demo", "--scenes", "30"], ["audit"]):
                result = subprocess.run([sys.executable, "-m", "edu_synth", *args, "--run-dir", tmp],
                                        cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            report = read_json(root / "fixture_dataset/summary.json")
            self.assertEqual(report["scenarios_processed"], 30)
            self.assertFalse(report["api_generated"])
            self.assertGreater(report["scenarios_with_pair"], 0)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "usage.sqlite"
        self.conf = provider_config("dashscope")
        self.environment = patch.dict(os.environ, {"DASHSCOPE_API_KEY": "fixture-key"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def ledger(self, budget):
        db = Ledger(self.path, budget)
        self.addCleanup(db.close)
        return db

    def test_budget_blocks_external_request(self):
        client = LiveClient(self.ledger(0.000001), self.conf)
        with patch.object(client, "fetch", side_effect=AssertionError):
            with self.assertRaises(BudgetReached):
                client.call("answer", {"fixture": True}, 100, contracts.answer)

    def test_shared_ledger_budget_and_run_spend(self):
        first = self.ledger(0.1)
        earlier = first.start("earlier", "answer", self.conf, {}, 0.06)
        first.finish(earlier, "earlier", "valid", 0.05, {}, {})
        second = Ledger(self.path, 0.1, "pilot-2")
        self.addCleanup(second.close)
        with self.assertRaises(BudgetReached):
            second.start("too-much", "pair", self.conf, {}, 0.06)
        with self.assertRaisesRegex(ServiceError, "different currency"):
            second.start("wrong-currency", "pair", dict(self.conf, currency="USD"), {}, 0.01)
        second.start("in-progress", "pair", self.conf, {}, 0.03)
        self.assertEqual(sum(row["estimated_spend"] for row in second.stats(cumulative=False)), 0.03)
        self.assertEqual(sum(row["estimated_spend"] for row in second.stats()), 0.08)
        self.assertEqual(sum(row["estimated_spend"] for row in first.stats(cumulative=False)), 0.05)
        resumed = Ledger(self.path, 0.1, "pilot-2")
        self.addCleanup(resumed.close)
        with self.assertRaises(BudgetReached):
            resumed.start("after-restart", "pair", self.conf, {}, 0.021)

    def test_valid_request_cached_and_secret_not_stored(self):
        ledger = self.ledger(1)
        client = LiveClient(ledger, self.conf)
        payload = {"choices": [{"message": {"content": json.dumps({"response": "讲解", "strategy": "direct"})}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 90, "completion_tokens": 20}}
        with patch.object(client, "fetch", return_value=payload) as fetch:
            first = client.call("answer", {"fixture": True}, 100, contracts.answer)
            second = client.call("answer", {"fixture": True}, 100, contracts.answer)
        self.assertEqual(first, second)
        self.assertEqual(fetch.call_count, 1)
        self.assertAlmostEqual(ledger.stats()[0]["estimated_spend"], (90 * 0.2 + 20 * 0.8) / 1e6)
        with sqlite3.connect(self.path) as connection:
            stored = str(connection.execute("SELECT * FROM requests").fetchall())
        self.assertNotIn("fixture-key", stored)

    def test_invalid_json_retries(self):
        client = LiveClient(self.ledger(1), self.conf)
        payload = {"choices": [{"message": {"content": " "}, "finish_reason": "stop"}]}
        with patch.object(client, "fetch", return_value=payload) as fetch:
            with self.assertRaises(contracts.InvalidOutput):
                client.call("answer", {"fixture": True}, 100, contracts.answer)
        self.assertEqual(fetch.call_count, 3)

    def test_provider_error_logged_with_secret_redacted(self):
        ledger = self.ledger(1)
        client = LiveClient(ledger, self.conf)
        body = b'{"error":{"code":"Arrearage","message":"Access denied. Key fixture-key"}}'
        error = HTTPError("https://example.invalid", 400, "Bad Request", {}, io.BytesIO(body))
        with patch.object(client, "fetch", side_effect=error) as fetch:
            with self.assertRaisesRegex(ServiceError, "Arrearage"):
                client.call("answer", {"fixture": True}, 100, contracts.answer)
        self.assertEqual(fetch.call_count, 1)
        with sqlite3.connect(self.path) as connection:
            message = connection.execute("SELECT message FROM requests").fetchone()[0]
        self.assertIn("[redacted]", message)
        self.assertNotIn("fixture-key", message)

    def test_bad_key_does_not_retry(self):
        client = LiveClient(self.ledger(1), self.conf)
        unauthorized = HTTPError("https://example.invalid", 401, "Unauthorized", {}, io.BytesIO())
        with patch.object(client, "fetch", side_effect=unauthorized) as fetch:
            with self.assertRaises(ServiceError):
                client.call("answer", {"fixture": True}, 100, contracts.answer)
        self.assertEqual(fetch.call_count, 1)


if __name__ == "__main__":
    unittest.main()
