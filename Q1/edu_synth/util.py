import hashlib
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parent.parent


def stable_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_text(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(content)
    tmp.replace(path)


def write_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def write_jsonl(path, rows):
    atomic_text(path, "".join(stable_json(row) + "\n" for row in rows))


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def normalize(value):
    return "".join(ch for ch in unicodedata.normalize("NFKC", value).casefold() if ch.isalnum())


def grams(value, n=3):
    value = normalize(value)
    if not value:
        return set()
    return {value[i:i+n] for i in range(len(value) - n + 1)} if len(value) >= n else {value}


class SimilarityIndex:
    def __init__(self, threshold):
        self.threshold = threshold
        self.entries = {}
        self.postings = defaultdict(list)

    def match(self, value, should_compare=lambda _: True):
        features = grams(value)
        if not features:
            return None
        counts = Counter(key for token in features for key in self.postings.get(token, ()))
        for key, common in counts.most_common():
            if should_compare(key) and common / (len(features) + self.entries[key] - common) >= self.threshold:
                return key
        return None

    def add(self, key, value):
        features = grams(value)
        self.entries[key] = len(features)
        for token in features:
            self.postings[token].append(key)


def allocate(total, weights):
    denominator = sum(weights.values())
    expected = {k: total * weight / denominator for k, weight in weights.items()}
    out = {k: math.floor(value) for k, value in expected.items()}
    order = sorted(expected, key=lambda k: (-(expected[k] - out[k]), k))
    for key in order[:total - sum(out.values())]:
        out[key] += 1
    return out


def intact_text(value):
    return isinstance(value, str) and re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)|\t(?:au|heta|ext(?:bf|it|tt)?|imes|anh)\b", value) is None


def plain(value, limit=8000):
    return intact_text(value) and 0 < len(value.strip()) <= limit


def one_line(value):
    return re.sub(r"\s+", " ", value).strip()
