import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from edu_synth.extension import ROUTES, TASK_MAP, plan, process
from edu_synth.expanded_cases import exercise
from edu_synth.extension_review import export, winners
from edu_synth.util import digest, write_json, write_jsonl


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.units=[dict(knowledge_point=k,unit_id=str(j),source_sha256="sha",split_group=str(j),split="train")
                    for j,k in enumerate(ROUTES)]
        self.rows=plan(self.units,2401)

    def test_all_parameters(self):
        for item in ROUTES.values():
            if item["topic"]:
                for n in range(2,14):
                    case=exercise(item["topic"],n)
                    self.assertIn(case.answer,case.solution)
                    self.assertNotEqual(case.correct_step,case.wrong_step)

    def test_coverage(self):
        self.assertEqual(Counter(x["task"] for x in self.rows),{k:25 for k in TASK_MAP})
        self.assertEqual(sum(bool(x["history"]) for x in self.rows),70)
        self.assertEqual(len({x["scenario_id"] for x in self.rows}),175)
        self.assertEqual(len(ROUTES),120)
        for x in self.rows:
            if x["task"]=="adapt":
                self.assertIn(x["next_case"]["stem"],x["chosen"])
                self.assertIn(x["next_case"]["stem"],x["rejected"])
                self.assertNotEqual(x["case"]["stem"],x["next_case"]["stem"])
                self.assertEqual("只写出第一步" in x["chosen"],x["direction"]=="down")
            if x["task"]=="assess":
                self.assertIn(x["student_evidence"],x["prefix"])

    def test_failed_rewrite(self):
        flash,plus=Mock(),Mock()
        flash.call.return_value="说出最终答案"
        plus.call.return_value=dict(equivalent=False,correct=True,follows=False,reason="改变意图")
        process(self.rows[0],flash,plus)
        self.assertEqual(plus.call.call_count,1)
        self.assertFalse(winners(self.rows[0]))

    def test_locked_fields_and_votes(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            write_json(root/"run.json",dict(seed=2401,plans=digest(self.rows)))
            row=self.rows[0]
            row.update(prompt=[dict(role="user",content=row["prefix"]+"\n"+row["original"])],
                       review=dict(equivalent=True,correct=True,follows=True),
                       votes=[dict(winner="A",side=k,defect=row["defect"]) for k in "AB"])
            write_jsonl(root/"records.jsonl",self.rows)
            stats=export(root,self.units,{})
            self.assertEqual(stats["train"],dict(sft=1,preference=0))
            row["chosen"]="外部替换"
            write_jsonl(root/"records.jsonl",self.rows)
            with self.assertRaises(ValueError):
                export(root,self.units,{})

    def test_isolated_adaptation(self):
        rows=plan(self.units,2401,True)
        for old,r in zip(self.rows,rows):
            if r["task"]!="adapt":
                self.assertEqual(old,r)
                continue
            self.assertEqual(r["scenario_id"],old["scenario_id"])
            self.assertEqual(r["chosen"].split("这次请写")[0].split("这次只需")[0],
                             r["rejected"].split("这次请写")[0].split("这次只需")[0])
            self.assertEqual("这次只需" in r["chosen"],r["direction"]=="down")
            for k in ("chosen","rejected"):
                self.assertEqual("提示：" in r[k],r["direction"]=="down")

    def test_topic_numbers(self):
        r=next(x for x in self.rows if x["topic"]=="F1分数")
        flash,plus=Mock(),Mock()
        flash.call.side_effect=lambda role,data,cap,validate:validate(dict(request="能讲讲F1分数吗？"))
        plus.call.return_value=dict(equivalent=False)
        process(r,flash,plus)
        self.assertNotIn("error",r)
