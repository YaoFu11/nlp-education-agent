import unittest
from unittest.mock import Mock

from edu_synth.quality import checks
from edu_synth.preference import audit_pair, rewrite_checked
from edu_synth.contracts import InvalidOutput


class QualityTests(unittest.TestCase):
    def test_arithmetic(self):
        self.assertIn("product_mismatch", checks("explain", "0.5 × 0.4 × 0.2 = 0.4"))
        for text in ("0.5 × 0.4 × 0.2 = 0.04", "1 × 1 + 2 × 2 = 5", "0.5 × 0.964 = 0.48"):
            self.assertFalse(checks("explain", text))

    def test_tensor_and_language(self):
        self.assertIn("repeat_axis_conflict", checks("quiz", "context.repeat(embs.shape[0], 1, 1) 得到 (N, num_steps, 4)"))
        self.assertIn("translation_direction", checks("quiz", '法语到英语，目标句是 "Ils regardent ."'))
        self.assertIn("string_weighting", checks("explain", "0.5 × “甲”"))
        self.assertTrue(checks("hint", "提示学生关注顺序。"))

    def test_dispute_needs_confirmation(self):
        item = dict(chosen="完整", scenario_id="a", defect="generic_feedback", source="教材", prompt=[])
        result = dict(assessment=dict(facts_ok=True), votes=[dict(mapped="chosen")]*2, rejected="空泛", accepted=False)
        plus = Mock()
        def judge(role, data, limit, validate):
            return validate(dict(facts_A=True, facts_B=True, winner=next(k for k,v in data["replies"].items() if v=="完整"),
                                 defect="generic_feedback", isolated=True, reason="缺乏行动建议"))
        plus.call.side_effect = judge
        audit_pair(plus, item, result)
        self.assertTrue(result["accepted"] and result["label_dispute"])
        result["assessment"]["facts_ok"] = False
        audit_pair(plus, item, result)
        self.assertFalse(result["accepted"])
        self.assertEqual(plus.call.call_count, 1)

    def test_changed_numbers(self):
        flash = Mock()
        flash.call.side_effect = lambda role, data, limit, validate: validate({"response":"请计算三加五。答案为八。"})
        with self.assertRaises(InvalidOutput):
            rewrite_checked(flash, dict(task="quiz", chosen="请计算二加五。提示：相加。", defect="answer_leakage", source="教材"))

    def test_unverified_chosen_never_enters_rewrite(self):
        from edu_synth.preference import trial
        plus, flash = Mock(), Mock()
        plus.call.side_effect = [dict(facts_ok=True, teaching_ok=True, reason="通过"),dict(verified=False,evidence="题设冲突")]
        item = dict(task="explain",chosen="例子",prompt=[],source="教材")
        result = trial(item,flash,plus,False,True)
        self.assertFalse(result["groups"])
        flash.call.assert_not_called()

    def test_content(self):
        from edu_synth.quality import contradiction, contrast_flags
        self.assertIn("outside_declared_vocabulary", checks("explain", "平滑，词汇表 V={甲,乙}，P(猫)=1/4"))
        self.assertFalse(checks("explain", "平滑，词汇表 V={甲,乙}，P(甲)=1/4"))
        self.assertTrue(checks("explain", '若将输入改为"abcx"，上下文变为"a,b,x"'))
        self.assertTrue(contradiction("题目关键条件缺失"))
        self.assertTrue(contrast_flags("diagnose", "因为缺少轴。"))
