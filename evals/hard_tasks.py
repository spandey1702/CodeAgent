"""
Harder eval tasks: real edge cases rather than textbook exercises.

Written once and run as-is, without tuning them until the agent fails. Each
hidden test checks only behaviour the prompt states, but the prompts contain
the usual traps: empty input, off-by-one boundaries, Unicode, concurrency and
ordering, a spec that differs from the obvious library, and one requirement
that's easy to read two ways.

Run with: python -m evals.weave_eval --suite hard
"""

HARD_TASKS = [
    {
        # Strict grammar: order, repeats, missing units, empty string
        "task_id": "parse_duration",
        "prompt": (
            "Write a Python function parse_duration(s: str) -> int that converts a duration "
            "string such as '1h30m', '45s' or '2h5s' into a total number of seconds. The string "
            "is one or more parts, each a non-negative integer followed by a unit: h, m or s. "
            "Units must appear in the order h, m, s, each at most once. No spaces or other "
            "characters are allowed. Raise ValueError for anything else, including the empty "
            "string."
        ),
        "test": (
            "import pytest\n"
            "from solution import parse_duration\n\n"
            "def test_valid():\n"
            "    assert parse_duration('1h30m') == 5400\n"
            "    assert parse_duration('45s') == 45\n"
            "    assert parse_duration('2h5s') == 7205\n"
            "    assert parse_duration('0s') == 0\n"
            "    assert parse_duration('90m') == 5400\n\n"
            "@pytest.mark.parametrize('bad', ['', 'h', '1x', '30m1h', '1h1h', '1h 30m', '-5s', "
            "'1.5h', '10'])\n"
            "def test_invalid(bad):\n"
            "    with pytest.raises(ValueError):\n"
            "        parse_duration(bad)\n"
        ),
    },
    {
        # Unicode: casefold (not lower), NFKC, combining marks, fullwidth
        "task_id": "same_username",
        "prompt": (
            "Write a Python function same_username(a: str, b: str) -> bool. Two usernames are "
            "the same if they are equal after Unicode NFKC normalization and full Unicode case "
            "folding, ignoring leading and trailing whitespace."
        ),
        "test": (
            "from solution import same_username\n\n"
            "def test_same_username():\n"
            "    assert same_username('Straße', 'STRASSE')\n"
            "    assert same_username('e\\u0301', '\\u00e9')\n"
            "    assert same_username('\\uff46\\uff4f\\uff4f', 'foo')\n"
            "    assert same_username('  bob ', 'BOB')\n"
            "    assert same_username('', '   ')\n"
            "    assert not same_username('foo', 'fo o')\n"
            "    assert not same_username('bob', 'rob')\n"
        ),
    },
    {
        # Off-by-one: 1-indexed pages, exact multiples, empty input, past the end
        "task_id": "paginate",
        "prompt": (
            "Write a Python function paginate(items: list, page: int, per_page: int) -> dict. "
            "Pages are numbered from 1. Return {'items': the items on that page, 'page': page, "
            "'total_pages': the number of pages, 'has_next': whether a later page exists}. "
            "total_pages is 0 when items is empty. A page number past the last page returns an "
            "empty 'items' list and has_next False. Raise ValueError if page < 1 or "
            "per_page < 1."
        ),
        "test": (
            "import pytest\n"
            "from solution import paginate\n\n"
            "def test_paginate():\n"
            "    assert paginate(list(range(10)), 1, 3) == "
            "{'items': [0, 1, 2], 'page': 1, 'total_pages': 4, 'has_next': True}\n"
            "    assert paginate(list(range(10)), 4, 3) == "
            "{'items': [9], 'page': 4, 'total_pages': 4, 'has_next': False}\n"
            "    assert paginate(list(range(9)), 3, 3) == "
            "{'items': [6, 7, 8], 'page': 3, 'total_pages': 3, 'has_next': False}\n"
            "    assert paginate([], 1, 5) == "
            "{'items': [], 'page': 1, 'total_pages': 0, 'has_next': False}\n"
            "    assert paginate([1, 2], 5, 1) == "
            "{'items': [], 'page': 5, 'total_pages': 2, 'has_next': False}\n\n"
            "def test_invalid():\n"
            "    with pytest.raises(ValueError):\n"
            "        paginate([1], 0, 1)\n"
            "    with pytest.raises(ValueError):\n"
            "        paginate([1], 1, 0)\n"
        ),
    },
    {
        # Ordering: get and update both refresh recency; capacity 0
        "task_id": "lru_cache",
        "prompt": (
            "Write a Python class LRUCache with __init__(self, capacity: int), get(self, key) and "
            "put(self, key, value). get returns the value for key, or -1 if the key is missing. "
            "put inserts or updates the key. Both get and put, including a put that updates an "
            "existing key, mark the key as most recently used. When an insert would exceed the "
            "capacity, evict the least recently used key first. A cache with capacity 0 stores "
            "nothing."
        ),
        "test": (
            "from solution import LRUCache\n\n"
            "def test_eviction_order():\n"
            "    c = LRUCache(2)\n"
            "    c.put(1, 1); c.put(2, 2)\n"
            "    assert c.get(1) == 1\n"
            "    c.put(3, 3)\n"
            "    assert c.get(2) == -1\n"
            "    c.put(4, 4)\n"
            "    assert c.get(1) == -1\n"
            "    assert c.get(3) == 3 and c.get(4) == 4\n\n"
            "def test_update_refreshes_recency():\n"
            "    c = LRUCache(2)\n"
            "    c.put('a', 1); c.put('b', 2); c.put('a', 10); c.put('c', 3)\n"
            "    assert c.get('b') == -1\n"
            "    assert c.get('a') == 10 and c.get('c') == 3\n\n"
            "def test_capacity_zero():\n"
            "    c = LRUCache(0)\n"
            "    c.put(1, 1)\n"
            "    assert c.get(1) == -1\n"
        ),
    },
    {
        # Concurrency: bounded workers, input-order results, which exception wins
        "task_id": "run_limited",
        "prompt": (
            "Write a Python function run_limited(funcs: list, max_workers: int) -> list that calls "
            "every zero-argument callable in funcs concurrently using threads, with at most "
            "max_workers running at the same time. Return their results in the same order as "
            "funcs, regardless of which finishes first. If any callable raises, still wait for "
            "all of them to finish, then re-raise the exception from the earliest callable in "
            "funcs that raised. Raise ValueError if max_workers < 1. An empty funcs returns []."
        ),
        "test": (
            "import threading\n"
            "import time\n"
            "import pytest\n"
            "from solution import run_limited\n\n"
            "def _make(i, delay):\n"
            "    def f():\n"
            "        time.sleep(delay)\n"
            "        return i\n"
            "    return f\n\n"
            "def test_results_in_input_order():\n"
            "    funcs = [_make(i, d) for i, d in enumerate([0.2, 0.0, 0.1, 0.05])]\n"
            "    assert run_limited(funcs, 4) == [0, 1, 2, 3]\n\n"
            "def test_respects_max_workers():\n"
            "    lock = threading.Lock()\n"
            "    state = {'now': 0, 'peak': 0}\n"
            "    def f():\n"
            "        with lock:\n"
            "            state['now'] += 1\n"
            "            state['peak'] = max(state['peak'], state['now'])\n"
            "        time.sleep(0.05)\n"
            "        with lock:\n"
            "            state['now'] -= 1\n"
            "        return 1\n"
            "    assert run_limited([f] * 10, 3) == [1] * 10\n"
            "    assert 2 <= state['peak'] <= 3\n\n"
            "def test_earliest_exception_by_input_order_after_all_finish():\n"
            "    done = []\n"
            "    def slow_ok():\n"
            "        time.sleep(0.2)\n"
            "        done.append('slow')\n"
            "        return 'ok'\n"
            "    def fail_late():\n"
            "        time.sleep(0.1)\n"
            "        raise KeyError('late')\n"
            "    def fail_early():\n"
            "        raise ValueError('early')\n"
            "    with pytest.raises(KeyError):\n"
            "        run_limited([slow_ok, fail_late, fail_early], 3)\n"
            "    assert done == ['slow']\n\n"
            "def test_edges():\n"
            "    assert run_limited([], 2) == []\n"
            "    with pytest.raises(ValueError):\n"
            "        run_limited([lambda: 1], 0)\n"
        ),
    },
    {
        # Laziness on infinite inputs and stability across equal items
        "task_id": "merge_sorted",
        "prompt": (
            "Write a Python function merge_sorted(*iterables) that lazily merges any number of "
            "iterables, each already sorted in ascending order, into one ascending iterator. It "
            "must work on infinite iterators without reading them fully. The merge is stable: "
            "when items compare equal, items from an earlier argument come first, and items "
            "from the same argument keep their order. Items only support comparison operators."
        ),
        "test": (
            "import functools\n"
            "from itertools import count, islice\n"
            "from solution import merge_sorted\n\n"
            "@functools.total_ordering\n"
            "class K:\n"
            "    def __init__(self, key, tag):\n"
            "        self.key, self.tag = key, tag\n"
            "    def __eq__(self, other):\n"
            "        return self.key == other.key\n"
            "    def __lt__(self, other):\n"
            "        return self.key < other.key\n"
            "    __hash__ = None\n\n"
            "def test_merge():\n"
            "    assert list(merge_sorted([1, 4, 7], [2, 5, 8], [3, 6, 9])) == list(range(1, 10))\n"
            "    assert list(merge_sorted([1, 1, 2], [1])) == [1, 1, 1, 2]\n"
            "    assert list(merge_sorted()) == []\n"
            "    assert list(merge_sorted([], [1], [])) == [1]\n\n"
            "def test_lazy_on_infinite_iterators():\n"
            "    assert list(islice(merge_sorted(count(0, 2), count(1, 2)), 6)) == [0, 1, 2, 3, 4, 5]\n\n"
            "def test_stable():\n"
            "    a = [K(1, 'a1'), K(2, 'a2')]\n"
            "    b = [K(1, 'b1'), K(2, 'b2')]\n"
            "    assert [k.tag for k in merge_sorted(a, b)] == ['a1', 'b1', 'a2', 'b2']\n"
        ),
    },
    {
        # Parsing: quoted commas, escaped quotes, empty fields, unterminated quote
        "task_id": "split_csv_line",
        "prompt": (
            "Write a Python function split_csv_line(line: str) -> list[str] that splits one line "
            "of CSV into fields. Fields are separated by commas. A field may be wrapped in double "
            "quotes, in which case it can contain commas, and a doubled quote \"\" inside it "
            "stands for one literal quote character. Quotes are removed from the returned field. "
            "Empty fields are kept, so 'a,,b' has three fields and the empty string has one empty "
            "field. Raise ValueError if a quoted field is never closed."
        ),
        "test": (
            "import pytest\n"
            "from solution import split_csv_line\n\n"
            "def test_split():\n"
            "    assert split_csv_line('a,b,c') == ['a', 'b', 'c']\n"
            "    assert split_csv_line('a,,b') == ['a', '', 'b']\n"
            "    assert split_csv_line('') == ['']\n"
            "    assert split_csv_line(',') == ['', '']\n"
            "    assert split_csv_line('\"x,y\",z') == ['x,y', 'z']\n"
            "    assert split_csv_line('\"say \"\"hi\"\"\",2') == ['say \"hi\"', '2']\n"
            "    assert split_csv_line('\"\"') == ['']\n"
            "    assert split_csv_line('a,\"\",b') == ['a', '', 'b']\n\n"
            "@pytest.mark.parametrize('bad', ['\"abc', 'a,\"b'])\n"
            "def test_unterminated(bad):\n"
            "    with pytest.raises(ValueError):\n"
            "        split_csv_line(bad)\n"
        ),
    },
    {
        # Dates: half-open range, weekends, holidays on weekends, reversed range
        "task_id": "business_days",
        "prompt": (
            "Write a Python function business_days(start: datetime.date, end: datetime.date, "
            "holidays=()) -> int that counts the weekdays (Monday to Friday) from start up to but "
            "not including end, skipping any date in holidays. If end is before start, return "
            "the negative of business_days(end, start, holidays). If start equals end the result "
            "is 0. A holiday that falls on a weekend has no extra effect."
        ),
        "test": (
            "from datetime import date\n"
            "from solution import business_days\n\n"
            "def test_business_days():\n"
            "    # 2024-01-01 is a Monday\n"
            "    assert business_days(date(2024, 1, 1), date(2024, 1, 8)) == 5\n"
            "    assert business_days(date(2024, 1, 6), date(2024, 1, 8)) == 0\n"
            "    assert business_days(date(2024, 1, 5), date(2024, 1, 6)) == 1\n"
            "    assert business_days(date(2024, 1, 1), date(2024, 1, 1)) == 0\n"
            "    assert business_days(date(2024, 1, 8), date(2024, 1, 1)) == -5\n"
            "    assert business_days(date(2024, 1, 1), date(2024, 1, 8), "
            "{date(2024, 1, 1), date(2024, 1, 6)}) == 4\n"
            "    assert business_days(date(2024, 1, 1), date(2024, 1, 8), "
            "[date(2024, 1, 1), date(2024, 1, 1)]) == 4\n"
            "    assert business_days(date(2024, 1, 1), date(2025, 1, 1)) == 262\n"
        ),
    },
    {
        # A real spec with subtle rules: numeric vs alphanumeric identifiers, build metadata
        "task_id": "compare_versions",
        "prompt": (
            "Write a Python function compare_versions(a: str, b: str) -> int that compares two "
            "Semantic Versioning 2.0.0 version strings. Return -1 if a has lower precedence, 0 if "
            "they have equal precedence, and 1 if a has higher precedence. Follow the SemVer "
            "2.0.0 precedence rules, including pre-release versions such as 1.0.0-alpha.1 and "
            "build metadata such as 1.0.0+build.5, which is ignored for precedence."
        ),
        "test": (
            "from solution import compare_versions\n\n"
            "ORDERED = ['1.0.0-1', '1.0.0-alpha', '1.0.0-alpha.1', '1.0.0-alpha.beta', "
            "'1.0.0-beta', '1.0.0-beta.2', '1.0.0-beta.11', '1.0.0-rc.1', '1.0.0', '1.9.0', "
            "'1.10.0', '2.0.0', '10.0.0']\n\n"
            "def test_precedence_chain():\n"
            "    for lower, higher in zip(ORDERED, ORDERED[1:]):\n"
            "        assert compare_versions(lower, higher) == -1, (lower, higher)\n"
            "        assert compare_versions(higher, lower) == 1, (higher, lower)\n\n"
            "def test_equal_and_build_metadata():\n"
            "    assert compare_versions('1.2.3', '1.2.3') == 0\n"
            "    assert compare_versions('1.0.0+build.1', '1.0.0+build.2') == 0\n"
            "    assert compare_versions('1.0.0-rc.1+build', '1.0.0-rc.1') == 0\n"
            "    assert compare_versions('1.0.0-alpha.10', '1.0.0-alpha.9') == 1\n"
        ),
    },
    {
        # Two readings: textwrap fills leftover space with part of a long word; this spec doesn't
        "task_id": "wrap_text",
        "prompt": (
            "Write a Python function wrap_text(text: str, width: int) -> list[str] that word-wraps "
            "text into lines of at most width characters. Words are separated by any run of "
            "whitespace (spaces, tabs, newlines). Lines are built greedily: put as many words on "
            "a line as fit, joined by single spaces. A word longer than width is first split into "
            "pieces of exactly width characters (the last piece may be shorter), and each piece "
            "is then placed like a word. Return [] if text has no words. Raise ValueError if "
            "width < 1."
        ),
        "test": (
            "import pytest\n"
            "from solution import wrap_text\n\n"
            "def test_wrap():\n"
            "    assert wrap_text('the quick brown fox', 10) == ['the quick', 'brown fox']\n"
            "    assert wrap_text('  a \\n\\t b  ', 5) == ['a b']\n"
            "    assert wrap_text('', 3) == []\n"
            "    assert wrap_text('   ', 3) == []\n"
            "    assert wrap_text('a b c d', 3) == ['a b', 'c d']\n"
            "    assert wrap_text('xyz', 1) == ['x', 'y', 'z']\n\n"
            "def test_long_words():\n"
            "    assert wrap_text('ab cdefgh', 4) == ['ab', 'cdef', 'gh']\n"
            "    assert wrap_text('abcdefgh xy', 4) == ['abcd', 'efgh', 'xy']\n"
            "    assert wrap_text('abcdef g', 4) == ['abcd', 'ef g']\n\n"
            "def test_invalid_width():\n"
            "    with pytest.raises(ValueError):\n"
            "        wrap_text('a', 0)\n"
        ),
    },
]
