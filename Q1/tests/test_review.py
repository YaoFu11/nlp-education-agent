import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from edu_synth.review import issues, review
from edu_synth.util import digest, read_jsonl, write_json, write_jsonl


class ReviewTests(unittest.TestCase):
    def test_leaked_instruction_and_partial_solution(self):
        for text in ("补足当轮要求的一段学生可见内容", "提示学生核对先修知识。", "引导学生回忆公式"):
            self.assertIn("teacher_instruction_in_reply", issues("hint", text))
        self.assertFalse(issues("hint", "你能先检查这个公式的分母吗？"))
        quiz = "计算 Micro-F1 第一步做什么？提示：先汇总所有类别的 TP。"
        self.assertIn("aggregation_answer_in_hint", issues("quiz", quiz))
        self.assertFalse(issues("explain", quiz))

    def test_review_exclusions_leave_source_unchanged(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "pilot_dataset"
            write_json(source / "summary.json", {"stage": "pilot", "splits": {"train": {"sft": {"count": 3}, "preference": {"count": 0}}}})
            rows = [{"messages": [{"content": text}]} for text in ("提示学生检查形状", "有问题的样例", "先看矩阵内维是否相等。")]
            for sub in (source, source / "metadata"):
                write_jsonl(sub / "preference/train.jsonl", [])
            write_jsonl(source / "sft/train.jsonl", rows)
            write_jsonl(source / "metadata/sft/train.jsonl", [dict(scenario_id=str(i), row=i, task="hint", unit_id="u", split_group="g") for i in range(3)])
            write_json(root / "decisions.json", {digest(rows[1]): {"scenario_id": "1", "reason": "超出教材依据"}})
            result = review(source, root / "decisions.json")
            self.assertEqual(result["excluded_rows"], 2)
            self.assertEqual(read_jsonl(source / "sft/train.jsonl"), rows)
            meta = read_jsonl(root / "reviewed_pilot_dataset/metadata/sft/train.jsonl")
            self.assertEqual([(m["row"], m["source_row"]) for m in meta], [(0, 2)])
