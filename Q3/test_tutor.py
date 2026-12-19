import unittest
import tempfile
from tutor import *


class Fixed:
    def choose(self,role,context,options):
        idx = 2 if role=="director" and "提示" in context["student"] else 0
        return options[idx],dict(agent=role)


class Test(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name)/"test.sqlite"
        self.bot = Tutor(Fixed(),self.path)

    def tearDown(self):
        self.bot.db.close()
        self.folder.cleanup()

    def test_grades(self):
        for topic,gold in zip(CARDS,[[5,20],[32],[.8],[.4],[8/15],[4]]):
            self.assertTrue(match(quiz(topic,0,0,0)["answer"],gold))
        for topic in CARDS:
            for level in range(3):
                for variant in range(2):
                    q = quiz(topic,0,level,variant)
                    self.assertFalse(match(q["answer"],q["trap"]))
                    self.assertTrue(match([round(x,3) for x in q["answer"]],q["answer"]))

    def test_numeric(self):
        self.assertEqual(parse("DF=20，TF=5",2),[5,20])
        self.assertEqual(parse("80%",1),[.8])
        self.assertEqual(parse("2/5",1),[.4])
        for item in ("3/0","我不确定","5 或 20","NaN","-","1e9999"):
            self.assertIsNone(parse(item,1))

    def test_isolation(self):
        self.bot.step("A","TF-IDF出一道题")
        self.bot.step("A","20,5")
        self.bot.db.close()
        self.bot=Tutor(Fixed(),self.path)
        self.bot.step("A","/new")
        self.assertIn("辨析",self.bot.step("A","再来一道")["reply"])
        self.assertFalse(self.bot.read("B")["states"])
        self.bot.step("A","/forget")
        self.assertEqual(self.bot.db.execute("select count(*) from events").fetchone()[0],0)
        self.assertFalse(self.bot.read("A")["states"])

    def test_hint(self):
        self.bot.step("A","精确率出一道基础题")
        self.assertNotIn("0.8",self.bot.step("A","提示")["reply"])
        self.bot.step("A","80%")
        self.assertEqual(self.bot.read("A")["states"]["精确率"]["m"],.575)
        self.bot.step("A","80%")
        self.assertEqual(self.bot.read("A")["states"]["精确率"]["attempts"],1)

    def test_progress(self):
        z=initial()
        for ok,expected in zip([False,False,True,True,False],["suspected","active","improving","resolved","active"]):
            update(z,ok,not ok,0)
            self.assertEqual(z["status"],expected)
        z=initial()
        for i in range(3):
            update(z,True,False,0)
        self.assertEqual(z["level"],1)

    def test_no_evidence(self):
        self.bot.step("A","二元组出一道题")
        self.bot.step("A","提示")
        self.assertEqual(self.bot.read("A")["states"]["二元组"]["attempts"],0)

    def test_anchor_answers(self):
        expected = [[5,20], [5*math.log(5)], [5*math.log(2)], [32],[63],[60],[.8],[9/11],[.75],[.4],[.45],[.5],[8/15],[18/31],[.6],[4],[2],[.8807970779778823]]
        for i,topic in enumerate(CARDS):
            for level in range(3):
                for variant in range(2):
                    self.assertTrue(match(quiz(topic,0,level,variant)["answer"],expected[i*3+level]),(topic,level))

    def test_chinese(self):
        self.assertEqual(parse("分别是五和二十。",2),[5,20])
        self.assertEqual(parse("五十",1),[50])
        self.assertIsNone(parse("我不知道",1))
