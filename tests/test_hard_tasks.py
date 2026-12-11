"""The hard eval tasks: every hidden test must pass on a known-good solution,
or the test is wrong and would count a correct agent as failing."""
import re

import pytest

from evals.hard_tasks import HARD_TASKS
from evals.weave_eval import TASKS, passes_hidden_test

REFERENCE = {
    "parse_duration": '''
import re

def parse_duration(s):
    m = re.fullmatch(r"(?:(\\d+)h)?(?:(\\d+)m)?(?:(\\d+)s)?", s)
    if not s or not m:
        raise ValueError(f"invalid duration: {s!r}")
    h, mins, secs = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mins * 60 + secs
''',
    "same_username": '''
import unicodedata

def _norm(s):
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", s).casefold()).strip()

def same_username(a, b):
    return _norm(a) == _norm(b)
''',
    "paginate": '''
def paginate(items, page, per_page):
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page must be at least 1")
    total = -(-len(items) // per_page)
    start = (page - 1) * per_page
    return {"items": items[start:start + per_page], "page": page,
            "total_pages": total, "has_next": page < total}
''',
    "lru_cache": '''
from collections import OrderedDict

class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.data = OrderedDict()

    def get(self, key):
        if key not in self.data:
            return -1
        self.data.move_to_end(key)
        return self.data[key]

    def put(self, key, value):
        if self.capacity <= 0:
            return
        if key in self.data:
            self.data.move_to_end(key)
        self.data[key] = value
        if len(self.data) > self.capacity:
            self.data.popitem(last=False)
''',
    "run_limited": '''
from concurrent.futures import ThreadPoolExecutor

def run_limited(funcs, max_workers):
    if max_workers < 1:
        raise ValueError("max_workers must be at least 1")
    if not funcs:
        return []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(f) for f in funcs]
    # leaving the with-block waited for every call
    return [f.result() for f in futures]
''',
    "merge_sorted": '''
import heapq

def merge_sorted(*iterables):
    return heapq.merge(*iterables)
''',
    "split_csv_line": '''
def split_csv_line(line):
    fields, i, n = [], 0, len(line)
    while True:
        if i < n and line[i] == '"':
            i += 1
            buf = []
            while True:
                if i >= n:
                    raise ValueError("unterminated quoted field")
                if line[i] == '"':
                    if i + 1 < n and line[i + 1] == '"':
                        buf.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(line[i])
                i += 1
            fields.append("".join(buf))
        else:
            j = line.find(",", i)
            j = n if j == -1 else j
            fields.append(line[i:j])
            i = j
        if i >= n:
            return fields
        i += 1
''',
    "business_days": '''
from datetime import timedelta

def business_days(start, end, holidays=()):
    if end < start:
        return -business_days(end, start, holidays)
    skip = set(holidays)
    count, day = 0, start
    while day < end:
        if day.weekday() < 5 and day not in skip:
            count += 1
        day += timedelta(days=1)
    return count
''',
    "compare_versions": '''
def _parse(v):
    v = v.split("+", 1)[0]
    core, _, pre = v.partition("-")
    return tuple(int(x) for x in core.split(".")), (pre.split(".") if pre else [])

def _cmp(x, y):
    return (x > y) - (x < y)

def compare_versions(a, b):
    (na, pa), (nb, pb) = _parse(a), _parse(b)
    if na != nb:
        return _cmp(na, nb)
    if not pa or not pb:
        return _cmp(not pa, not pb)  # no pre-release ranks higher
    for x, y in zip(pa, pb):
        if x == y:
            continue
        if x.isdigit() and y.isdigit():
            return _cmp(int(x), int(y))
        if x.isdigit() or y.isdigit():
            return -1 if x.isdigit() else 1
        return _cmp(x, y)
    return _cmp(len(pa), len(pb))
''',
    "wrap_text": '''
def wrap_text(text, width):
    if width < 1:
        raise ValueError("width must be at least 1")
    pieces = []
    for word in text.split():
        pieces.extend(word[i:i + width] for i in range(0, len(word), width))
    lines, current = [], ""
    for piece in pieces:
        if not current:
            current = piece
        elif len(current) + 1 + len(piece) <= width:
            current += " " + piece
        else:
            lines.append(current)
            current = piece
    if current:
        lines.append(current)
    return lines
''',
}


def test_ten_tasks_with_unique_ids_distinct_from_easy_set():
    ids = [t["task_id"] for t in HARD_TASKS]
    assert len(ids) == 10 and len(set(ids)) == 10
    assert not set(ids) & {t["task_id"] for t in TASKS}


def test_every_task_has_a_reference_solution():
    assert set(REFERENCE) == {t["task_id"] for t in HARD_TASKS}


@pytest.mark.parametrize("task", HARD_TASKS, ids=lambda t: t["task_id"])
def test_prompt_names_what_the_test_imports(task):
    imported = re.search(r"from solution import (\w+)", task["test"]).group(1)
    assert imported in task["prompt"]


@pytest.mark.parametrize("task", HARD_TASKS, ids=lambda t: t["task_id"])
def test_hidden_test_passes_on_reference_solution(task):
    score = passes_hidden_test({"final_code": REFERENCE[task["task_id"]]}, task["test"])
    assert score == {"passed": True, "detail": ""}, score["detail"]


@pytest.mark.parametrize("task", HARD_TASKS, ids=lambda t: t["task_id"])
def test_hidden_test_fails_on_an_empty_stub(task):
    """A test that passes on a do-nothing stub would measure nothing."""
    name = re.search(r"from solution import (\w+)", task["test"]).group(1)
    stub = f"class {name}:\n    def __init__(self, *a): pass\n    def get(self, k): return None\n    def put(self, k, v): pass\n" \
        if name[0].isupper() else f"def {name}(*args, **kwargs):\n    return None\n"
    assert passes_hidden_test({"final_code": stub}, task["test"])["passed"] is False
