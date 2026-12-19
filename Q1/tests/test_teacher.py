import unittest
from unittest.mock import Mock
from edu_synth.contracts import InvalidOutput
from edu_synth.teacher import protect,restore
from edu_synth.teacher_review import balance
from edu_synth.teacher_recovery import restore_original
from edu_synth.workload import compare_levels


class TeacherTests(unittest.TestCase):
    def setUp(self):
        self.base=dict(scenario_id="s",chosen="第一步，甲和乙。结果是 23。",rejected="再看看。",task="assess",
                       case=dict(stem="求和",solution="得到答案",correct_step="甲和乙",wrong_step="乙和丙"),
                       next_case=None,history=[],prefix="证据",original="请评价")

    def test_protected(self):
        draft,tokens=protect(self.base,"chosen")
        self.assertEqual(list(tokens.values()),["甲和乙","23"])
        self.assertEqual(restore(self.base,"chosen",draft),self.base["chosen"])
        for t in (draft+"45",draft.replace("⟦A⟧",""),"⟦B⟧⟦A⟧"):
            with self.assertRaises(InvalidOutput):
                restore(self.base,"chosen",t)

    def test_length_balance_per_task(self):
        rows=[dict(task="hint",scenario_id=str(i),chosen="甲"*n,rejected="乙"*3)
              for i,n in enumerate((1,2,3,4))]
        self.assertEqual(balance(rows),{"1","2","3"})

    def test_recovery(self):
        plus=Mock()
        plus.call.return_value=dict(equivalent=False,correct=True,follows=True)
        result=restore_original(self.base,dict(self.base,error="invalid"),plus)
        self.assertEqual(result["route"],"original")
        self.assertNotIn("votes",result)
        self.assertEqual(result["chosen"],self.base["chosen"])

    def test_level_requires_hint(self):
        client=Mock()
        client.call.side_effect=[dict(direction="down",winner=s,level_A=a,level_B=b,hint_A=True,
                                      hint_B=False,valid_A=True,valid_B=True) for s,a,b in
                                 [("A","basic","advanced"),("B","advanced","basic")]]
        votes=compare_levels(client,dict(self.base,prompt=[],direction="down"))
        self.assertEqual([v["defect"] for v in votes],["other","other"])

    def test_length_control_preserves_original(self):
        from edu_synth.length_control import alternative
        r=dict(self.base,topic="加一平滑",case=dict(self.base["case"],principle="各项都加一。"),task="explain")
        for index in (0,1):
            text=alternative(r,index)
            self.assertIn("各项都加一。",text)
            self.assertNotIn("结果是 23",text)
            self.assertEqual(r["rejected"],"再看看。")

    def test_unconfirmed_vote(self):
        from edu_synth.length_control import compare
        plus=Mock()
        plus.call.side_effect=[dict(winner=k,defect="poor_scaffolding") for k in "AA"]
        r=dict(self.base,prompt=[],defect="poor_scaffolding")
        self.assertFalse(compare(r,plus)["accepted"])
