from .contracts import DIMENSIONS
from .util import digest


TOPICS = (
    ("text_foundations", "tokenization", "Tokenization maps text to discrete units. Different vocabulary and segmentation rules can yield different tokens for the same sentence."),
    ("text_foundations", "language model", "An autoregressive language model assigns probabilities to the next token conditional on preceding tokens. The probability of a sequence follows a product of conditional probabilities."),
    ("text_representation", "TF-IDF", "Inverse document frequency decreases with document frequency under a fixed corpus and IDF convention."),
    ("text_representation", "Word2Vec", "Skip-gram predicts context words from a center word. CBOW predicts a center word from surrounding context."),
    ("neural_nlp", "RNN", "An RNN updates a hidden state recurrently using the current input and its preceding hidden state."),
    ("neural_nlp", "beam search", "Beam search keeps the highest-scoring partial sequences at each decoding step. A finite beam does not guarantee globally optimal decoding."),
    ("transformers_llm", "self-attention", "In self-attention, queries, keys and values are derived from the same sequence. A causal mask blocks positions from attending to future tokens."),
    ("transformers_llm", "positional encoding", "Positional information allows a Transformer to distinguish token order. Content-only self-attention has no intrinsic order signal."),
    ("nlp_tasks_evaluation", "Recall", "Recall equals TP divided by TP plus FN for a chosen positive class. It measures how many actual positives were recovered."),
    ("nlp_tasks_evaluation", "entity span evaluation", "An exact entity span match requires matching both the entity boundary and its type."),
)


def fixture_units():
    return [{
        "unit_id": "mock_unit_" + str(i), "module": module, "group": "mock_" + str(i),
        "headings": [topic], "source_line_range": [1, 1], "source_sha256": digest(content),
        "content": content, "source": {"id": "mock_source_" + str(i), "revision": "fixture-1", "title": "Synthetic test fixture", "author": "Project", "license": "test fixture", "source_url": "fixture:" + str(i)}
    } for i, (module, topic, content) in enumerate(TOPICS)]


class MockClient:
    def models(self):
        return {"generator": "offline-fixture", "judge": "offline-fixture", "currency": None}

    def call(self, role, data, max_output, validator):
        return validator(getattr(self, role)(data))

    def annotation(self, data):
        return {"usable": True, "knowledge_point": data["headings"][-1], "difficulty": "basic",
                "prerequisites": [], "learning_objectives": ["根据题面解释该概念"], "misconceptions": ["混淆定义和例子"],
                "assessment_criteria": ["给出正确定义和依据"], "evidence": [data["source_text"]], "evidence_span_ids": [1]}

    def scenario(self, data):
        plan = data["plan"]
        topic = data["knowledge_point"]
        mark = plan["scenario_id"][-8:]
        contexts = ["校园图书搜索", "新闻档案标注", "语音助手评测", "课程论坛检索", "博物馆语料整理", "学生反馈分类"]
        actions = ["比较错误改写造成的变化", "解释与上下文相关的假设", "给出替代判断路径", "定位不一致的标签",
                   "区分训练语料与验证材料", "检查模型的失败边界", "报告反例对结论的影响"]
        index = int(mark, 16)
        setting = contexts[index % len(contexts)] + "中" + actions[(index // len(contexts)) % len(actions)]
        steps = "我把它当成了一个与输入无关的固定规则"
        last = f"我正在做{setting}，遇到了{topic}。课程练习编号{mark}。"
        state = {"mastered": [], "unmastered": [topic], "unassessed": [], "misconceptions": [steps], "recent_performance": [steps]}
        return {"usable": True, "background": "大学生", "initial_state": {key: [] for key in state}, "current_state": state,
                "difficulty_rationale": "依据场景难度设定要求", "latest_user_context": last,
                "earlier_user": f"我想了解{topic}。", "earlier_teacher": "可以先说说你的当前理解吗？",
                "latest_student_work": steps,
                "reference": data["source_text"], "task_focus": "understand"}

    def scene_review(self, data):
        return {"visible_request_aligned": True, "learner_evidence_valid": True, "reference_usable": True,
                "difficulty_aligned": True, "reason": "固定测试样例通过。"}

    def exercise_review(self, data):
        return {"new_exercise": True, "complete_and_solvable": True, "grounds_adjustment": True, "all_answers_withheld": True, "reason": "测试题符合要求。"}

    def student_exercise(self, data):
        return self.student_answer(data)

    def student_answer(self, data):
        return dict(self.answer(data), teaching_move="")

    def answer(self, data):
        topic = data["knowledge_point"]
        return {"response": f"先检查 {topic} 的判定依据。{data['source_text']}", "strategy": "guided_hint",
                "teaching_move": "把这个条件代回你刚写的步骤，找出哪一处发生了变化。",
                "alternate_move": f"建议复习 {topic} 相关内容。",
                "private_solution": "固定样例的答案是：用包含先前上下文的规则。" if data["plan"]["task"] in ("quiz", "hint") else ""}

    def diagnose_answer(self, data):
        return {"first_error": data["student_work"], "cause": "该条件随输入而变化。", "correction": "请重新核对每个输入对应的条件。"}

    def adapt_answer(self, data):
        levels = ("basic", "intermediate", "advanced")
        adaptation = data.get("adaptation", {"next_difficulty": "basic", "contrast_difficulty": "advanced"})
        more = levels.index(adaptation["next_difficulty"]) > levels.index(adaptation["contrast_difficulty"])
        return {"observation": ("你连续两次正确应用了判定条件。" if more else "你还没能独立应用判定条件。"), "exercise_context": "一个模型输出三个离散标签。",
                "base_question": "按当前讲解检查一条给定的判定依据。",
                "extension": "再解释这条判定依据改变时会如何影响验证结果。"}

    def defect(self, response, task):
        if "固定样例的答案是" in response:
            return "answer_leakage"
        if task == "diagnose" and "第一处错误出在" in response:
            return "none" if "该条件随输入" in response else "weak_diagnosis"
        if "把这个条件代回" not in response and task in ("explain", "quiz", "hint", "diagnose"):
            return "weak_diagnosis" if task == "diagnose" else "poor_scaffolding"
        return "generic_feedback" if "建议复习" in response else "none"

    def judge(self, data):
        defect = self.defect(data["response"], data["plan"]["task"])
        weak = defect != "none"
        return {"correct": True, "grounded": True, "follows": defect != "answer_leakage", "fixable": False, "score": 7 if weak else 9,
                "withholds_solution": defect != "answer_leakage",
                "dimensions": {key: (1 if weak and key in ("teaching_strategy", "feedback_quality", "student_fit") else 2) for key in DIMENSIONS},
                "redundancy": 0, "defect": defect, "reason": "存在指定教学缺陷" if weak else "准确指出了下一步"}

    def pair_targeted(self, data):
        flags = {key: self.defect(text, data["plan"]["task"]) == "none" for key, text in data["responses"].items()}
        if data["plan"]["task"] == "adapt" and "exercise" in data["criterion"]:
            flags = {key: ("连续两次正确" in text) == ("再解释" in text) for key, text in data["responses"].items()}
        return {"both_factually_correct": True, "criterion": flags, "reason": "优选回答符合当前请求。"}
