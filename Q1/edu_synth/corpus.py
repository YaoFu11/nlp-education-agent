import re
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .util import SimilarityIndex, atomic_text, digest, normalize, read_json


HEAD = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})")
DIRECTIVE = re.compile(r"^\s*(?::(?:label|begin_tab|end_tab|numref):|!\[)")


def sources_from(path):
    items = read_json(path)
    required = ("id", "module", "group", "title", "author", "revision", "license", "license_url", "source_url")
    if not isinstance(items, list) or not items:
        raise ValueError("The source manifest must be a non-empty JSON list")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or any(not isinstance(item.get(k), str) or not item[k].strip() for k in required):
            raise ValueError("Each source needs an ID, grouping fields, version, attribution and license metadata")
        if item["id"] in seen:
            raise ValueError("Duplicate source ID: " + item["id"])
        seen.add(item["id"])
        if bool(item.get("local_path")) == bool(item.get("download_url")):
            raise ValueError("Specify exactly one local_path or download_url")
    return items


def fetch_source(source, manifest_path, cache, allow_download):
    if source.get("local_path"):
        return (Path(manifest_path).resolve().parent / source["local_path"]).read_text(encoding="utf-8")
    url = source["download_url"]
    if urlsplit(url).scheme != "https":
        raise ValueError("Source downloads require HTTPS: " + source["id"])
    target = Path(cache) / (digest(url) + ".md")
    if target.exists():
        return target.read_text(encoding="utf-8")
    if not allow_download:
        return None
    with urlopen(Request(url, headers={"User-Agent": "nlp-education-synthesis/1"}), timeout=30) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Source exceeds the Markdown size limit: " + source["id"])
    result = data.decode("utf-8-sig")
    atomic_text(target, result)
    return result


def markdown_blocks(text):
    headings = []
    lines = []
    first = 1
    fence = None
    math = False
    sequence = text.replace("\r\n", "\n").splitlines()
    for number, raw in enumerate(sequence, 1):
        mark = FENCE.match(raw)
        head = HEAD.match(raw) if not fence and not math else None
        if head:
            if lines:
                yield tuple(title for _, title in headings), first, number - 1, "\n".join(lines)
                lines = []
            level = len(head[1])
            headings = [(depth, title) for depth, title in headings if depth < level]
            headings.append((level, head[2].strip()))
            first = number + 1
            continue
        if mark:
            marker = mark[1]
            if not fence:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence) and raw.strip() == marker:
                fence = None
        elif not fence and raw.strip().count("$$") % 2:
            math = not math
        if fence or math or not DIRECTIVE.match(raw):
            lines.append(raw)
    if lines:
        yield tuple(title for _, title in headings), first, len(sequence), "\n".join(lines)


def paragraphs(body):
    buffer = []
    fence = None
    math = False
    for line in body.splitlines():
        mark = FENCE.match(line)
        if mark:
            marker = mark[1]
            if not fence:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence) and line.strip() == marker:
                fence = None
        elif not fence and line.strip().count("$$") % 2:
            math = not math
        if not line.strip() and not fence and not math and buffer:
            yield "\n".join(buffer)
            buffer = []
        elif line.strip() or buffer:
            buffer.append(line)
    if buffer:
        yield "\n".join(buffer)


def document_slices(text, max_chars=4500):
    for headings, start, end, body in markdown_blocks(text):
        tail = headings[-1].casefold() if headings else ""
        if re.match(r"^(exercises?|discussions?|references?|bibliography|summary)\b", tail):
            continue
        body = body.strip()
        if len(body) < 220:
            continue
        if len(body) <= max_chars:
            yield headings, start, end, body
            continue
        pending, length = [], 0
        for paragraph in paragraphs(body):
            if pending and (length + len(paragraph) + 2 > max_chars):
                if length >= 220:
                    yield headings, start, end, "\n\n".join(pending)
                pending, length = [], 0
            if len(paragraph) > max_chars:
                continue
            pending.append(paragraph)
            length += len(paragraph) + (2 if length else 0)
        if pending and length >= 220:
            yield headings, start, end, "\n\n".join(pending)


def collect(manifest, cache, download, workers):
    sources = sources_from(manifest)
    with ThreadPoolExecutor(max_workers=min(workers, 6)) as pool:
        pages = list(pool.map(lambda row: fetch_source(row, manifest, cache, download), sources))
    pools = defaultdict(deque)
    missing = []
    index = SimilarityIndex(0.88)
    for source, page in zip(sources, pages):
        if page is None:
            missing.append(source["id"])
            continue
        for headings, start, end, content in document_slices(page):
            if index.match(content) is not None:
                continue
            unit_id = "unit_" + digest([source["id"], source["revision"], headings, content])[:16]
            index.add(unit_id, content)
            pools[source["group"]].append({
                "unit_id": unit_id, "module": source["module"], "group": source["group"],
                "headings": list(headings), "source_line_range": [start, end],
                "source_sha256": digest(page), "content": content,
                "source": {key: val for key, val in source.items() if key != "local_path"}
            })
    output = []
    while any(pools.values()):
        for group in sorted(pools):
            if pools[group]:
                output.append(pools[group].popleft())
    return output, missing


def split_units(units, weights, seed):
    parent = {row["unit_id"]: row["unit_id"] for row in units}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    known = {}
    for row in units:
        uid = row["unit_id"]
        for key in (("group", row["group"]), ("document", row["source"]["id"]), ("concept", normalize(row["knowledge_point"]))):
            if not key[1]:
                continue
            if key in known:
                parent[root(uid)] = root(known[key])
            else:
                known[key] = uid
    buckets = defaultdict(list)
    for row in units:
        buckets[root(row["unit_id"])].append(row)
    if len(buckets) < len(weights):
        raise ValueError("Not enough independent knowledge/source groups for all splits")
    sizes = Counter()
    totals = Counter(row["module"] for row in units)
    by_module = {key: Counter() for key in weights}
    output = []
    denom = sum(weights.values())
    ordered = sorted(buckets.values(), key=lambda rows: (-len(rows), digest([seed, sorted(row["unit_id"] for row in rows)])))
    for i, rows in enumerate(ordered):
        counts = Counter(row["module"] for row in rows)
        empty = [k for k in weights if sizes[k] == 0]
        keys = empty if len(ordered) - i <= len(empty) else list(weights)

        def penalty(key):
            weight = weights[key] / denom
            goal = max(1, len(units) * weight)
            delta = ((sizes[key] + len(rows) - goal) ** 2 - (sizes[key] - goal) ** 2) / goal
            for module, count in counts.items():
                target = max(1, totals[module] * weight)
                current = by_module[key][module]
                delta += 0.4 * (((current + count - target) ** 2 - (current - target) ** 2) / target)
            return delta, digest([seed, key])

        split = min(keys, key=penalty)
        sizes[split] += len(rows)
        by_module[split].update(counts)
        group_id = "group_" + digest(sorted(row["unit_id"] for row in rows))[:16]
        output.extend(dict(row, split=split, split_group=group_id) for row in rows)
    return output
