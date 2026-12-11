"""The heavy eval tasks: every hidden test must pass on a known-good solution,
or the test is wrong and would count a correct agent as failing; and must fail
on a do-nothing stub, or it measures nothing."""
import re

import pytest

from evals.heavy_tasks import HEAVY_TASKS
from evals.weave_eval import passes_hidden_test

REFERENCE = {
    "todo_api": '''
import re

class TodoAPI:
    def __init__(self):
        self._todos = {}
        self._next_id = 1

    @staticmethod
    def _error(status, message):
        return status, {"error": message}

    @staticmethod
    def _valid_title(title):
        return isinstance(title, str) and title.strip() != ""

    def handle(self, method, path, body=None):
        if path == "/todos":
            if method == "GET":
                return 200, [dict(self._todos[i]) for i in sorted(self._todos)]
            if method == "POST":
                if not isinstance(body, dict) or set(body) != {"title"} or not self._valid_title(body["title"]):
                    return self._error(400, "body must be {'title': <non-empty string>}")
                todo = {"id": self._next_id, "title": body["title"], "done": False}
                self._todos[self._next_id] = todo
                self._next_id += 1
                return 201, dict(todo)
            return self._error(405, "method not allowed")

        match = re.fullmatch(r"/todos/([^/]+)", path)
        if not match:
            return self._error(404, "not found")
        raw = match.group(1)
        if not re.fullmatch(r"[0-9]+", raw) or int(raw) < 1:
            return self._error(404, "not found")
        if method not in ("GET", "PATCH", "DELETE"):
            return self._error(405, "method not allowed")
        todo_id = int(raw)
        if todo_id not in self._todos:
            return self._error(404, "not found")
        todo = self._todos[todo_id]

        if method == "GET":
            return 200, dict(todo)
        if method == "DELETE":
            del self._todos[todo_id]
            return 204, None
        if not isinstance(body, dict) or not body or set(body) - {"title", "done"}:
            return self._error(400, "body must hold title and/or done")
        if "title" in body and not self._valid_title(body["title"]):
            return self._error(400, "title must be a non-empty string")
        if "done" in body and not isinstance(body["done"], bool):
            return self._error(400, "done must be a bool")
        todo.update(body)
        return 200, dict(todo)
''',
    "expression_evaluator": '''
import re

_TOKEN = re.compile(r"\\s*(?:(\\d+\\.\\d*|\\.\\d+|\\d+)|([A-Za-z_]\\w*)|(\\*\\*|[-+*/()]))")

def _tokenize(expr):
    tokens, pos = [], 0
    expr = expr.rstrip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            raise ValueError(f"unexpected character at {pos}")
        number, name, op = m.groups()
        if number is not None:
            tokens.append(("num", float(number) if "." in number else int(number)))
        elif name is not None:
            tokens.append(("var", name))
        else:
            tokens.append(("op", op))
        pos = m.end()
    return tokens

class _Parser:
    def __init__(self, tokens):
        self.tokens, self.i = tokens, 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None)

    def take(self, op):
        if self.peek() == ("op", op):
            self.i += 1
            return True
        return False

    def parse(self):
        if not self.tokens:
            raise ValueError("empty expression")
        node = self.expr()
        if self.i != len(self.tokens):
            raise ValueError("unexpected token")
        return node

    def expr(self):
        node = self.term()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = self.tokens[self.i][1]; self.i += 1
            node = ("bin", op, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.peek() in (("op", "*"), ("op", "/")):
            op = self.tokens[self.i][1]; self.i += 1
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.take("-"):
            return ("neg", self.unary())
        if self.take("+"):
            return self.unary()
        return self.power()

    def power(self):
        node = self.atom()
        if self.take("**"):
            return ("bin", "**", node, self.unary())
        return node

    def atom(self):
        kind, value = self.peek()
        if kind in ("num", "var"):
            self.i += 1
            return (kind, value)
        if self.take("("):
            node = self.expr()
            if not self.take(")"):
                raise ValueError("missing )")
            return node
        raise ValueError("expected a number, name or (")

def _eval(node, variables):
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "var":
        return variables[node[1]]
    if kind == "neg":
        return -_eval(node[1], variables)
    _, op, left, right = node
    a, b = _eval(left, variables), _eval(right, variables)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        return a / b
    return a ** b

def evaluate(expr, variables=None):
    tree = _Parser(_tokenize(expr)).parse()   # parse fully first: malformed beats unknown name
    return _eval(tree, variables or {})
''',
    "ledger": '''
import threading

class InsufficientFunds(Exception):
    pass

class Ledger:
    def __init__(self):
        self._balances = {}
        self._lock = threading.Lock()

    @staticmethod
    def _check(amount):
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive int")

    def deposit(self, account, amount):
        self._check(amount)
        with self._lock:
            self._balances[account] = self._balances.get(account, 0) + amount

    def withdraw(self, account, amount):
        self._check(amount)
        with self._lock:
            if self._balances.get(account, 0) < amount:
                raise InsufficientFunds(account)
            self._balances[account] -= amount

    def transfer(self, source, target, amount):
        self._check(amount)
        if source == target:
            raise ValueError("source and target are the same account")
        with self._lock:
            if self._balances.get(source, 0) < amount:
                raise InsufficientFunds(source)
            self._balances[source] -= amount
            self._balances[target] = self._balances.get(target, 0) + amount

    def balance(self, account):
        with self._lock:
            return self._balances.get(account, 0)

    def total(self):
        with self._lock:
            return sum(self._balances.values())
''',
    "token_bucket": '''
import time

class TokenBucket:
    def __init__(self, rate, capacity, clock=time.monotonic):
        if rate <= 0 or capacity <= 0:
            raise ValueError("rate and capacity must be positive")
        self.rate, self.capacity, self.clock = rate, capacity, clock
        self.tokens = float(capacity)
        self.last = clock()

    def _refill(self):
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
        self.last = now

    def _check(self, cost):
        if cost < 0 or cost > self.capacity:
            raise ValueError("cost must be between 0 and capacity")

    def allow(self, cost=1):
        self._check(cost)
        self._refill()
        if self.tokens >= cost:
            self.tokens -= cost
            return True
        return False

    def wait_time(self, cost=1):
        self._check(cost)
        self._refill()
        return max(0.0, (cost - self.tokens) / self.rate)
''',
    "retry_backoff": '''
import time

def retry(func, attempts, base_delay, max_delay, retry_on=(Exception,), sleep=time.sleep):
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    for n in range(attempts):
        try:
            return func()
        except retry_on:
            if n == attempts - 1:
                raise
            sleep(min(max_delay, base_delay * 2 ** n))
''',
    "build_order": '''
import heapq

def build_order(deps):
    nodes = set(deps)
    for ds in deps.values():
        nodes.update(ds)
    waiting = {n: 0 for n in nodes}
    users = {n: set() for n in nodes}
    for target, ds in deps.items():
        for d in set(ds):
            users[d].add(target)
            waiting[target] += 1
    ready = [n for n in nodes if waiting[n] == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        n = heapq.heappop(ready)
        order.append(n)
        for user in users[n]:
            waiting[user] -= 1
            if waiting[user] == 0:
                heapq.heappush(ready, user)
    if len(order) != len(nodes):
        raise ValueError("dependency cycle")
    return order
''',
    "json_diff": '''
def _same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b

def diff(old, new, path=()):
    out = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            if key not in new:
                out.append(("removed", path + (key,), old[key]))
            elif key not in old:
                out.append(("added", path + (key,), new[key]))
            else:
                out.extend(diff(old[key], new[key], path + (key,)))
    elif isinstance(old, list) and isinstance(new, list):
        for i in range(max(len(old), len(new))):
            if i >= len(new):
                out.append(("removed", path + (i,), old[i]))
            elif i >= len(old):
                out.append(("added", path + (i,), new[i]))
            else:
                out.extend(diff(old[i], new[i], path + (i,)))
    elif not _same(old, new):
        out.append(("changed", path, old, new))
    return out
''',
    "parse_query": '''
from urllib.parse import unquote

def parse_query(qs):
    if qs.startswith("?"):
        qs = qs[1:]
    out = {}
    for segment in qs.split("&"):
        if not segment:
            continue
        key, _, value = segment.partition("=")
        decode = lambda s: unquote(s.replace("+", " "))
        out.setdefault(decode(key), []).append(decode(value))
    return out
''',
    "url_shortener": '''
import re

ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

class CodeTakenError(ValueError):
    pass

def _base62(n):
    out = ""
    while n:
        n, r = divmod(n, 62)
        out = ALPHABET[r] + out
    return out

class ShortenerService:
    def __init__(self):
        self._urls, self._visits = {}, {}
        self._generated_for = {}   # url -> its live generated code
        self._ever_used = set()
        self._counter = 0

    def shorten(self, url, custom_code=None):
        if not isinstance(url, str) or not re.fullmatch(r"https?://\\S+", url):
            raise ValueError(f"invalid url: {url!r}")
        if custom_code is None:
            if url in self._generated_for:
                return self._generated_for[url]
            while True:
                self._counter += 1
                code = _base62(self._counter)
                if code not in self._ever_used:
                    break
            self._generated_for[url] = code
        else:
            if not isinstance(custom_code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{3,20}", custom_code):
                raise ValueError(f"invalid code: {custom_code!r}")
            if custom_code in self._ever_used:
                raise CodeTakenError(custom_code)
            code = custom_code
        self._ever_used.add(code)
        self._urls[code], self._visits[code] = url, 0
        return code

    def _require(self, code):
        if code not in self._urls:
            raise KeyError(code)

    def resolve(self, code):
        self._require(code)
        self._visits[code] += 1
        return self._urls[code]

    def stats(self, code):
        self._require(code)
        return {"url": self._urls[code], "visits": self._visits[code]}

    def delete(self, code):
        self._require(code)
        url = self._urls.pop(code)
        del self._visits[code]
        if self._generated_for.get(url) == code:
            del self._generated_for[url]

class ShortenerAPI:
    def __init__(self, service=None):
        self.service = service if service is not None else ShortenerService()

    @staticmethod
    def _error(status, message):
        return status, {"error": message}

    def handle(self, method, path, body=None):
        if path == "/shorten":
            if method != "POST":
                return self._error(405, "method not allowed")
            if not isinstance(body, dict) or "url" not in body or set(body) - {"url", "code"}:
                return self._error(400, "body must be {'url': ..., 'code': optional}")
            try:
                code = self.service.shorten(body["url"], body.get("code"))
            except CodeTakenError:
                return self._error(409, "code already taken")
            except ValueError as e:
                return self._error(400, str(e))
            return 201, {"code": code, "url": body["url"]}
        stats = re.fullmatch(r"/stats/([^/]+)", path)
        single = re.fullmatch(r"/([^/]+)", path)
        if not stats and not single:
            return self._error(404, "not found")
        allowed = ("GET",) if stats else ("GET", "DELETE")
        if method not in allowed:
            return self._error(405, "method not allowed")
        try:
            if stats:
                return 200, self.service.stats(stats.group(1))
            code = single.group(1)
            if method == "GET":
                return 302, {"location": self.service.resolve(code)}
            self.service.delete(code)
            return 204, None
        except KeyError:
            return self._error(404, "unknown code")
''',
    "kv_store_transactions": '''
_DELETED = object()

class KVStore:
    def __init__(self):
        self._data = {}
        self._layers = []   # one dict of changes per open transaction

    def _lookup(self, key):
        for layer in reversed(self._layers):
            if key in layer:
                value = layer[key]
                return None if value is _DELETED else value
        return self._data.get(key)

    def _write(self, key, value):
        if self._layers:
            self._layers[-1][key] = value
        elif value is _DELETED:
            self._data.pop(key, None)
        else:
            self._data[key] = value

    def set(self, key, value):
        if value is None:
            raise ValueError("value must not be None")
        self._write(key, value)

    def get(self, key):
        return self._lookup(key)

    def delete(self, key):
        if self._lookup(key) is None:
            raise KeyError(key)
        self._write(key, _DELETED)

    def snapshot(self):
        view = dict(self._data)
        for layer in self._layers:
            for key, value in layer.items():
                if value is _DELETED:
                    view.pop(key, None)
                else:
                    view[key] = value
        return view

    def count(self, value):
        return sum(1 for v in self.snapshot().values() if v == value)

    def begin(self):
        self._layers.append({})

    def commit(self):
        if not self._layers:
            raise RuntimeError("no open transaction")
        for key, value in self._layers.pop().items():
            self._write(key, value)

    def rollback(self):
        if not self._layers:
            raise RuntimeError("no open transaction")
        self._layers.pop()
''',
}

STUB_CLASS = (
    "class {name}:\n"
    "    def __init__(self, *args, **kwargs): pass\n"
    "    def __getattr__(self, attr): return lambda *args, **kwargs: None\n"
)
STUB_FUNCTION = "def {name}(*args, **kwargs):\n    return None\n"


def _imported(task):
    return re.search(r"from solution import (\w+)", task["test"]).group(1)


def test_task_ids_are_unique():
    ids = [t["task_id"] for t in HEAVY_TASKS]
    assert len(ids) == len(set(ids))


def test_every_task_has_a_reference_solution():
    assert set(REFERENCE) == {t["task_id"] for t in HEAVY_TASKS}


@pytest.mark.parametrize("task", HEAVY_TASKS, ids=lambda t: t["task_id"])
def test_prompt_names_what_the_test_imports(task):
    assert _imported(task) in task["prompt"]


@pytest.mark.parametrize("task", HEAVY_TASKS, ids=lambda t: t["task_id"])
def test_hidden_test_passes_on_reference_solution(task):
    score = passes_hidden_test({"final_code": REFERENCE[task["task_id"]]}, task["test"])
    assert score == {"passed": True, "detail": ""}, score["detail"]


@pytest.mark.parametrize("task", HEAVY_TASKS, ids=lambda t: t["task_id"])
def test_hidden_test_fails_on_a_do_nothing_stub(task):
    name = _imported(task)
    stub = (STUB_CLASS if name[0].isupper() else STUB_FUNCTION).format(name=name)
    assert passes_hidden_test({"final_code": stub}, task["test"])["passed"] is False
