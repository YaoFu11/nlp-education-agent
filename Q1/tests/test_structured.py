import unittest
from dataclasses import replace
from unittest.mock import Mock
from edu_synth.structured import TOPICS, TASKS, build, verify, generate, compare


class StructuredTests(unittest.TestCase):
    def setUp(self):
        self.units=[dict(knowledge_point=k,unit_id=str(j),split="train",split_group=str(j),
                         content="教材",source={},source_sha256="hash") for j,k in enumerate(TOPICS)]

    def test_domain(self):
        for topic in TOPICS.values():
            for n in range(2,14):
                case=build(topic,n)
                verify(topic,n,case)
                with self.assertRaises(ValueError):
                    verify(topic,n,replace(case,answer="999"))

    def test_alignment(self):
        records=generate(self.units,2301)
        self.assertEqual(records,generate(self.units,2301))
        self.assertEqual(len(records),len(TASKS)*len(TOPICS))
        for r in records:
            i,c=r["item"],r["case"]
            if i["task"] in ("diagnose","feedback"):
                self.assertIn(c["wrong_step"],i["prompt"][-1]["content"])
            if i["task"]=="diagnose":
                self.assertIn(c["cause"],i["chosen"])
                self.assertNotIn(c["cause"],r["rejected"])
            if i["task"]=="quiz":
                self.assertEqual(i["chosen"],c["stem"]+"\n提示："+c["hint"])
                self.assertIn(c["answer"],r["rejected"])
            if i["task"]=="feedback":
                self.assertIn(c["action"],i["chosen"])
                self.assertNotIn(c["action"],r["rejected"])

    def test_split(self):
        self.units[0].update(split="test",split_group="1")
        with self.assertRaises(ValueError):
            generate(self.units,2301)

    def test_review(self):
        client=Mock()
        for order,label,expected in [("AB","poor_scaffolding",True),("AA","poor_scaffolding",False),("AB","other",False)]:
            r=generate(self.units,2301)[0]
            client.call.side_effect=[dict(winner=k,defect=label,reason="理由") for k in order]
            compare(client,r)
            self.assertEqual(r["groups"]["C"]["accepted"],expected)
            self.assertEqual(set(client.call.call_args.args[1]),{"dialogue","replies"})

    def test_review_deduplicates(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from edu_synth.structured_review import review
        from edu_synth.util import write_jsonl
        rows=generate(self.units,2301)
        for r in rows:
            r["groups"]["C"]={"votes":[dict(chosen_side=k,winner=k,defect=r["item"]["defect"]) for k in "AB"]}
        with TemporaryDirectory() as d:
            root=Path(d)
            write_jsonl(root/"records.jsonl",rows)
            self.assertEqual(sum(review(root).values()),26)
            rows[0]["rejected"]="意外改动"
            write_jsonl(root/"records.jsonl",rows)
            with self.assertRaises(ValueError):
                review(root)
