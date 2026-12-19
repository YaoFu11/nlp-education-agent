from collections import Counter

from .contracts import LEVELS, TASK_FOCUS
from .teaching import OPERATORS
from .util import allocate, digest


DIFFICULTY = {
    "basic": "Use one concept, one small concrete case and one inference or calculation. Give all inputs. The learner is new to this specific concept but can know prerequisites.",
    "intermediate": "Use a familiar NLP case requiring two connected steps, a justified comparison, or a concrete error diagnosis. The learner can already recall the relevant definitions.",
    "advanced": "Use transfer to a new toy case, comparison across conditions, or at least two connected decisions with justification. The learner has demonstrated the relevant prerequisites. Extra jargon and unrelated background never make a case advanced."
}
ADAPT_OPTIONS = {"basic": ("same", "up"), "intermediate": ("down", "same", "up"), "advanced": ("down", "same")}


def ranked_series(quotas, seed):
    items = [(label, i) for label, amount in quotas.items() for i in range(amount)]
    return [label for label, _ in sorted(items, key=lambda item: digest([seed, item]))]


def adaptation_for(level, sequence, seed):
    options = ADAPT_OPTIONS[level]
    index = LEVELS.index(level)
    direction = options[int(digest([seed, sequence, "adapt"])[:8], 16) % len(options)]
    target_index = index + {"down": -1, "same": 0, "up": 1}[direction]
    alternatives = [i for i in range(len(LEVELS)) if i != target_index]
    alternative = max(alternatives, key=lambda i: (abs(i - target_index), -abs(i - index)))
    return {"direction": direction, "next_difficulty": LEVELS[target_index], "contrast_difficulty": LEVELS[alternative]}


def plan_wave(units, config, count, offset, split_mix=None, operator_mix=None, coverage=False, preference_fraction=None):
    scene_seed = config.get("scene_seed", config["seed"])
    seed = [scene_seed, offset]
    weights = (config.get("pilot_split_weights") if coverage else split_mix) or config["split_weights"]
    split_quota = allocate(count, weights)
    fraction = config["preference_fraction"] if preference_fraction is None else preference_fraction
    preference_total = allocate(count, {"yes": fraction, "no": 1 - fraction})["yes"]
    preference_quota = allocate(preference_total, split_quota)
    task_quota = allocate(count, config["task_weights"])
    difficulty = ranked_series(allocate(count, config["difficulty_weights"]), [seed, "difficulty"])
    modes = ranked_series(allocate(count, {"multi": config["multiturn_fraction"], "single": 1 - config["multiturn_fraction"]}), [seed, "turns"])
    operator_weights = config["operator_weights"]
    attempted_tasks = Counter()
    slots = []
    for split in split_quota:
        by_operator = (operator_mix or {}).get(split) or operator_weights
        operators = ranked_series(allocate(preference_quota[split], by_operator), [seed, split, "operators"])
        for operator in operators:
            eligible = [task for task, supported in OPERATORS.items() if operator in supported]
            task = max(eligible, key=lambda key: (task_quota[key] - attempted_tasks[key], -attempted_tasks[key],
                                                  digest([seed, split, key, len(slots)])))
            attempted_tasks[task] += 1
            slots.append((split, task, operator))
        slots.extend((split, None, None) for _ in range(split_quota[split] - len(operators)))
    remaining = [max(0, task_quota[task] - attempted_tasks[task]) for task in task_quota]
    task_fill = iter(ranked_series(allocate(count - preference_total, dict(zip(task_quota, remaining))), [seed, "remaining_tasks"])
                     if preference_total < count else [])
    slots = [(split, task or next(task_fill), operator) for split, task, operator in slots]
    slots = sorted(enumerate(slots), key=lambda entry: digest([seed, "slot", entry]))
    pools = {split: [u for u in units if u["split"] == split] for split in split_quota}
    used = Counter()
    for n, ((_, (split, task, operator)), level, mode) in enumerate(zip(slots, difficulty, modes)):
        pool = pools[split]
        if not pool:
            raise ValueError(f"Split {split} has no knowledge units")
        unit = min(pool, key=lambda row: (used[row["unit_id"]],
                                          abs(LEVELS.index(row["difficulty"]) - LEVELS.index(level)),
                                          digest([seed, n, row["unit_id"]])))
        used[unit["unit_id"]] += 1
        sequence = n + offset
        scene_id = "scene_" + digest([scene_seed, sequence, unit["unit_id"], task, level])[:20]
        plan = {"scenario_id": scene_id, "unit_id": unit["unit_id"], "split": split, "split_group": unit["split_group"],
                "task": task, "task_focus": TASK_FOCUS[task], "difficulty": level, "student_level": level,
                "multiturn": mode == "multi", "preference": operator is not None, "contrast_operator": operator,
                "variation": sequence, "language": config["language"]}
        if task == "adapt":
            plan["adaptation"] = adaptation_for(level, sequence, seed)
        yield unit, plan
