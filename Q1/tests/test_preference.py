import unittest
from unittest.mock import Mock
from tempfile import TemporaryDirectory
from pathlib import Path

from edu_synth.preference import evaluate, mechanical, trial, export, negative, verdict, rewrite
from edu_synth.contracts import InvalidOutput
from edu_synth.util import read_jsonl, intact_text


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.item = dict(task="explain", split="test", scenario_id="sample", unit_id="u", split_group="g",
                         prompt=[{"role":"user","content":"举例说明"}], source="教材", chosen="定义。\n\n举例。",
                         defect="poor_scaffolding")
        self.check = dict(facts_ok=True, teaching_ok=True, reason="事实正确")
        self.votes = [dict(winner=k, defect="poor_scaffolding", reason="示例更清楚") for k in "AB"]

    def test_same_negative_for_two_judges(self):
        plus, flash = Mock(), Mock()
        plus.call.side_effect = [self.check, self.check, *self.votes]
        flash.call.side_effect = ["只给定义", self.check, *self.votes, self.check, *self.votes]
        record = trial(self.item, flash, plus, True)
        self.assertEqual(record["groups"]["B"]["rejected"], record["groups"]["C"]["rejected"])
        self.assertNotEqual(record["groups"]["A"]["rejected"], record["groups"]["C"]["rejected"])
        self.assertNotIn("chosen", flash.call.call_args_list[-1].args[1])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            export([record], root, "ABC")
            self.assertFalse(read_jsonl(root/"C/preference/train.jsonl"))
            self.assertEqual(read_jsonl(root/"C/preference/test.jsonl")[0]["prompt"], self.item["prompt"])

    def test_disagreement_wrong_defect_and_failed_facts(self):
        for facts, votes in ((False, self.votes), (True, self.votes[:1]*2),
                             (True, [dict(v,defect="generic_feedback") for v in self.votes])):
            client = Mock()
            client.call.side_effect = [dict(self.check, facts_ok=facts), *votes]
            self.assertFalse(evaluate(client, self.item, "测试")["accepted"])

    def test_bad_chosen_skips_generation(self):
        plus, flash = Mock(), Mock()
        plus.call.return_value = dict(self.check, teaching_ok=False)
        self.assertFalse(trial(self.item,flash,plus,True)["groups"])
        flash.call.assert_not_called()

    def test_duplicate_invalid_tie_and_broken_tau(self):
        with self.assertRaises(InvalidOutput):
            negative(dict(response=self.item["chosen"]), self.item)
        self.assertEqual(verdict(dict(self.votes[0],winner="tie"))["winner"], "uncertain")
        self.assertFalse(intact_text("窗口大小 $\tau=3$"))

    def test_mechanical_diagnosis(self):
        item = dict(self.item, chosen="第一行。\n\n原因。\n\n修正。", defect="weak_diagnosis")
        self.assertEqual(mechanical(item), "第一行。\n\n修正。")

    def test_supplement_preserves_stem_and_hides_old_exercise(self):
        flash = Mock()
        flash.call.return_value = "新题答案是 0.8。"
        item = dict(self.item, defect="answer_leakage", task="quiz", chosen="计算 12/15。")
        self.assertEqual(rewrite(flash, item), "计算 12/15。\n\n新题答案是 0.8。")
        self.assertNotIn("dialogue", flash.call.call_args.args[1])

    def test_contradictory_votes_never_count_as_agreement(self):
        client = Mock()
        bad = verdict(dict(self.votes[0], winner="tie"))
        client.call.side_effect = [self.check, bad, bad]
        result = evaluate(client, self.item, "测试")
        self.assertFalse(result["consistent"])
        self.assertFalse(result["accepted"])
