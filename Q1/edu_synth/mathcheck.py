import re
from fractions import Fraction

from .util import digest, normalize


METRICS = {
    "precision": "precision",
    "precisionandrecall": "precision",
    "recall": "recall",
    "f1": "f1",
    "f1score": "f1",
    "f1andaveraging": "f1"
}
VALUE = re.compile(r"最终结果\s*[:：=＝]\s*([0-9]+(?:\s*/\s*[0-9]+|(?:\.[0-9]+)?\s*[%％]?))(?![0-9.%％/])")


def specification(unit, plan):
    metric = METRICS.get(normalize(unit["knowledge_point"]))
    if unit["group"] != "evaluation_metrics" or not metric or plan["task"] != "assess" or plan["difficulty"] != "basic":
        return None
    index = int(digest(plan["scenario_id"])[:8], 16)
    tp = 3 + index % 12
    fp = 1 + (index // 12) % 8
    fn = fp + 1 + (index // 96) % 8
    target = {"precision": Fraction(tp, tp + fp), "recall": Fraction(tp, tp + fn), "f1": Fraction(2 * tp, 2 * tp + fp + fn)}[metric]
    return {"metric": metric, "counts_text": f"TP={tp}, FP={fp}, FN={fn}", "expected_fraction": str(target)}


def check_response(text, spec):
    values = VALUE.findall(text)
    if len(values) != 1:
        return False
    entry = values[0].replace(" ", "").replace("％", "%")
    try:
        if entry.endswith("%"):
            result = Fraction(entry[:-1]) / 100
        else:
            result = Fraction(entry)
        return abs(result - Fraction(spec["expected_fraction"])) <= Fraction(1, 2000)
    except (ValueError, ZeroDivisionError):
        return False
