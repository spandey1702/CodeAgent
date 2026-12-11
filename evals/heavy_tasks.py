"""
Heavy eval tasks: multi-method classes, small APIs and parsers, not one-liners.

Each task asks for a whole component with several behaviours and error paths:
an in-memory REST-style API, an expression parser that must not use eval, a
thread-safe ledger, a rate limiter with an injectable clock, retry with
backoff, dependency ordering, a nested JSON diff, and query-string parsing.
Hidden tests check only behaviour the prompt states.

Written once and committed before any run, like hard_tasks.py.
Run with: python -m evals.weave_eval --suite heavy
"""
from textwrap import dedent

HEAVY_TASKS = [
    {
        "task_id": "todo_api",
        "prompt": dedent("""\
            Write a Python class TodoAPI: an in-memory REST-style API for todo items. It has one
            public method, handle(self, method: str, path: str, body=None) -> tuple, which returns
            (status_code, response_body).

            Routes:
            - POST /todos with body {"title": <non-empty string>} and no other fields creates a
              todo and returns 201 and {"id": <int>, "title": <title>, "done": False}. Ids start
              at 1 and increase by 1. An id is never reused, even after a delete.
            - GET /todos returns 200 and a list of all todos ordered by id.
            - GET /todos/<id> returns 200 and that todo.
            - PATCH /todos/<id> with a body holding "title" (a non-empty string) and/or "done"
              (a bool) updates those fields and returns 200 and the updated todo.
            - DELETE /todos/<id> deletes the todo and returns 204 and None.

            Errors:
            - 400 and {"error": <message>} when the body is missing or not a dict, has a field
              that route doesn't accept, has a wrong type (title must be a str, done must be a
              bool, and an int is not a bool), has an empty or whitespace-only title, or, for
              PATCH, has no fields at all.
            - 404 and {"error": <message>} for an id that doesn't exist, an id that isn't a
              positive integer (such as /todos/abc or /todos/0), or an unknown path. A trailing
              slash is not allowed: /todos/ is an unknown path.
            - 405 and {"error": <message>} for a method that a known path doesn't support.

            Returned todos must be copies: changing them must not change the stored data."""),
        "test": dedent("""\
            import pytest
            from solution import TodoAPI

            def test_create_list_get():
                api = TodoAPI()
                assert api.handle('POST', '/todos', {'title': 'a'}) == (201, {'id': 1, 'title': 'a', 'done': False})
                assert api.handle('POST', '/todos', {'title': 'b'})[1]['id'] == 2
                assert api.handle('GET', '/todos') == (200, [
                    {'id': 1, 'title': 'a', 'done': False}, {'id': 2, 'title': 'b', 'done': False}])
                assert api.handle('GET', '/todos/2') == (200, {'id': 2, 'title': 'b', 'done': False})

            def test_patch_delete_and_ids_not_reused():
                api = TodoAPI()
                api.handle('POST', '/todos', {'title': 'a'})
                assert api.handle('PATCH', '/todos/1', {'done': True}) == (200, {'id': 1, 'title': 'a', 'done': True})
                assert api.handle('PATCH', '/todos/1', {'title': 'z', 'done': False}) == (200, {'id': 1, 'title': 'z', 'done': False})
                assert api.handle('DELETE', '/todos/1') == (204, None)
                assert api.handle('GET', '/todos/1')[0] == 404
                assert api.handle('POST', '/todos', {'title': 'c'})[1]['id'] == 2
                assert api.handle('GET', '/todos') == (200, [{'id': 2, 'title': 'c', 'done': False}])

            def _is_error(result, status):
                code, body = result
                return code == status and isinstance(body, dict) and 'error' in body

            @pytest.mark.parametrize('body', [None, 'x', {}, {'title': ''}, {'title': '  '}, {'title': 5},
                                              {'title': 'a', 'extra': 1}, {'title': 'a', 'done': True}])
            def test_post_400(body):
                api = TodoAPI()
                assert _is_error(api.handle('POST', '/todos', body), 400)
                assert api.handle('GET', '/todos') == (200, [])

            @pytest.mark.parametrize('body', [None, {}, {'done': 'yes'}, {'done': 1}, {'title': ''},
                                              {'title': 3}, {'id': 5}])
            def test_patch_400(body):
                api = TodoAPI()
                api.handle('POST', '/todos', {'title': 'a'})
                assert _is_error(api.handle('PATCH', '/todos/1', body), 400)
                assert api.handle('GET', '/todos/1') == (200, {'id': 1, 'title': 'a', 'done': False})

            @pytest.mark.parametrize('method,path', [('GET', '/todos/99'), ('GET', '/todos/abc'), ('GET', '/todos/0'),
                                                     ('GET', '/todos/-1'), ('DELETE', '/todos/99'), ('GET', '/nope'),
                                                     ('GET', '/todos/'), ('GET', '/todos/1/extra')])
            def test_404(method, path):
                api = TodoAPI()
                api.handle('POST', '/todos', {'title': 'a'})
                assert _is_error(api.handle(method, path), 404)

            def test_patch_missing_id_404():
                assert _is_error(TodoAPI().handle('PATCH', '/todos/99', {'done': True}), 404)

            @pytest.mark.parametrize('method,path', [('PUT', '/todos'), ('DELETE', '/todos'),
                                                     ('POST', '/todos/1'), ('PUT', '/todos/1')])
            def test_405(method, path):
                api = TodoAPI()
                api.handle('POST', '/todos', {'title': 'a'})
                assert _is_error(api.handle(method, path, {'title': 'b'}), 405)

            def test_returns_copies():
                api = TodoAPI()
                created = api.handle('POST', '/todos', {'title': 'a'})[1]
                created['title'] = 'hacked'
                api.handle('GET', '/todos/1')[1]['done'] = True
                api.handle('GET', '/todos')[1][0]['id'] = 42
                assert api.handle('GET', '/todos/1') == (200, {'id': 1, 'title': 'a', 'done': False})
            """),
    },
    {
        "task_id": "expression_evaluator",
        "prompt": dedent("""\
            Write a Python function evaluate(expr: str, variables: dict | None = None) that
            evaluates an arithmetic expression without using eval, exec or compile.

            Support integer and decimal number literals, variable names (letters, digits and
            underscores, not starting with a digit) looked up in variables, the binary operators
            + - * / and **, unary minus and unary plus, and parentheses. Precedence and
            associativity follow Python: ** binds tighter than a unary minus on its left (so
            -2**2 is -4), ** is right-associative (2**3**2 is 512) and its right operand may
            have a unary sign (2**-1 is 0.5); * and / bind tighter than + and -, and are
            left-associative. / is true division. Whitespace is ignored. Integer arithmetic
            stays int, except for /.

            Raise KeyError for an unknown variable, ZeroDivisionError for division by zero, and
            ValueError for anything malformed: empty input, unbalanced parentheses, unknown
            characters, two operands in a row, function calls and so on. Malformed input raises
            ValueError even if it also contains an unknown variable."""),
        "test": dedent("""\
            import pytest
            from solution import evaluate

            def test_arithmetic():
                assert evaluate('1 + 2 * 3') == 7
                assert evaluate('(1 + 2) * 3') == 9
                assert evaluate('10 / 4') == 2.5
                assert evaluate('7 - 2 - 1') == 4
                assert evaluate('8 / 2 / 2') == 2.0
                assert evaluate('1.5 * 2') == 3.0
                assert isinstance(evaluate('2 * 3'), int)

            def test_powers_and_unary():
                assert evaluate('-2**2') == -4
                assert evaluate('2**3**2') == 512
                assert evaluate('2**-1') == 0.5
                assert evaluate('--3') == 3
                assert evaluate('+4') == 4
                assert evaluate('(-2)**2') == 4

            def test_variables():
                assert evaluate('x * (y + 1)', {'x': 3, 'y': 4}) == 15
                assert evaluate('rate_2 * 2', {'rate_2': 1.5}) == 3.0
                with pytest.raises(KeyError):
                    evaluate('a + 1')
                with pytest.raises(KeyError):
                    evaluate('a', {})

            @pytest.mark.parametrize('expr', ['1/0', '1/(2-2)'])
            def test_zero_division(expr):
                with pytest.raises(ZeroDivisionError):
                    evaluate(expr)

            @pytest.mark.parametrize('expr', ['', '   ', '1 +', '(1 + 2', '1 + 2)', '2 $ 3', "__import__('os')",
                                              'abs(1)', '1 2', '()', '3 **', '1..2', 'x y'])
            def test_malformed(expr):
                with pytest.raises(ValueError):
                    evaluate(expr, {'x': 1, 'y': 2})

            def test_malformed_beats_unknown_variable():
                with pytest.raises(ValueError):
                    evaluate('unknown(1)')
            """),
    },
    {
        "task_id": "ledger",
        "prompt": dedent("""\
            Write a thread-safe Python class Ledger that tracks account balances as integers
            (cents), and an exception class InsufficientFunds(Exception) in the same module.

            Methods:
            - deposit(account: str, amount: int)
            - withdraw(account: str, amount: int)
            - transfer(source: str, target: str, amount: int)
            - balance(account: str) -> int, which is 0 for an account never seen
            - total() -> int, the sum of all balances

            amount must be a positive int, and a bool is not accepted; otherwise raise
            ValueError. withdraw and transfer raise InsufficientFunds if the source balance is
            less than amount, and then change nothing. A transfer to the same account raises
            ValueError. transfer is atomic: no thread ever sees money that has left the source
            but not yet reached the target, so total() is correct even while other threads are
            transferring."""),
        "test": dedent("""\
            import random
            import threading
            import pytest
            from solution import Ledger, InsufficientFunds

            def test_basic():
                ledger = Ledger()
                assert ledger.balance('x') == 0
                ledger.deposit('a', 100)
                ledger.withdraw('a', 30)
                ledger.transfer('a', 'b', 50)
                assert (ledger.balance('a'), ledger.balance('b'), ledger.total()) == (20, 50, 70)

            def test_insufficient_changes_nothing():
                ledger = Ledger()
                ledger.deposit('a', 10)
                with pytest.raises(InsufficientFunds):
                    ledger.withdraw('a', 11)
                with pytest.raises(InsufficientFunds):
                    ledger.transfer('a', 'b', 11)
                assert ledger.balance('a') == 10 and ledger.balance('b') == 0

            @pytest.mark.parametrize('amount', [0, -5, 1.5, True, '10'])
            def test_bad_amounts(amount):
                ledger = Ledger()
                ledger.deposit('a', 100)
                for call in (lambda: ledger.deposit('a', amount), lambda: ledger.withdraw('a', amount),
                             lambda: ledger.transfer('a', 'b', amount)):
                    with pytest.raises(ValueError):
                        call()
                assert ledger.balance('a') == 100 and ledger.balance('b') == 0

            def test_same_account_transfer():
                ledger = Ledger()
                ledger.deposit('a', 5)
                with pytest.raises(ValueError):
                    ledger.transfer('a', 'a', 1)

            def test_concurrent_transfers_conserve_money():
                ledger = Ledger()
                accounts = ['a', 'b', 'c', 'd']
                for account in accounts:
                    ledger.deposit(account, 1000)
                errors, totals = [], []

                def worker(seed):
                    rng = random.Random(seed)
                    for _ in range(2000):
                        source, target = rng.sample(accounts, 2)
                        try:
                            ledger.transfer(source, target, rng.randint(1, 50))
                        except InsufficientFunds:
                            pass
                        except Exception as e:
                            errors.append(e)

                def auditor():
                    for _ in range(500):
                        totals.append(ledger.total())

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
                threads.append(threading.Thread(target=auditor))
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                assert errors == []
                assert ledger.total() == 4000
                assert sum(ledger.balance(a) for a in accounts) == 4000
                assert all(ledger.balance(a) >= 0 for a in accounts)
                assert set(totals) == {4000}
            """),
    },
    {
        "task_id": "token_bucket",
        "prompt": dedent("""\
            Write a Python class TokenBucket implementing a token-bucket rate limiter.

            __init__(self, rate: float, capacity: float, clock=time.monotonic): rate is the
            number of tokens added per second, capacity is the maximum number of tokens, and
            clock is a zero-argument function that returns the current time in seconds. The
            bucket starts full.

            allow(self, cost: float = 1) -> bool: first add the tokens earned since the last
            refill, never going above capacity. Then, if at least cost tokens are available,
            remove them and return True; otherwise return False and remove nothing.

            wait_time(self, cost: float = 1) -> float: how many seconds until allow(cost) would
            succeed, or 0.0 if it would succeed now. It doesn't consume tokens.

            Raise ValueError if rate or capacity is not positive, or if cost is negative or
            greater than capacity."""),
        "test": dedent("""\
            import pytest
            from solution import TokenBucket

            class Clock:
                def __init__(self):
                    self.t = 100.0
                def __call__(self):
                    return self.t

            def test_burst_then_refill():
                clock = Clock()
                bucket = TokenBucket(2, 4, clock=clock)
                assert all(bucket.allow() for _ in range(4))
                assert not bucket.allow()
                clock.t += 0.5
                assert bucket.allow()
                assert not bucket.allow()

            def test_refill_is_capped():
                clock = Clock()
                bucket = TokenBucket(1, 3, clock=clock)
                clock.t += 1000
                assert bucket.allow(3)
                assert not bucket.allow(0.5)

            def test_failed_allow_consumes_nothing():
                clock = Clock()
                bucket = TokenBucket(1, 5, clock=clock)
                assert bucket.allow(4)
                assert not bucket.allow(2)
                assert bucket.allow(1)

            def test_wait_time():
                clock = Clock()
                bucket = TokenBucket(2, 4, clock=clock)
                assert bucket.wait_time(4) == 0.0
                assert bucket.allow(4)
                assert bucket.wait_time(1) == pytest.approx(0.5)
                assert bucket.wait_time(3) == pytest.approx(1.5)
                assert bucket.allow() is False
                clock.t += 0.5
                assert bucket.wait_time(1) == pytest.approx(0.0)

            def test_zero_cost():
                clock = Clock()
                bucket = TokenBucket(1, 1, clock=clock)
                assert bucket.allow()
                assert bucket.allow(0)

            def test_invalid():
                with pytest.raises(ValueError):
                    TokenBucket(0, 1)
                with pytest.raises(ValueError):
                    TokenBucket(1, 0)
                bucket = TokenBucket(1, 2)
                with pytest.raises(ValueError):
                    bucket.allow(3)
                with pytest.raises(ValueError):
                    bucket.allow(-1)
                with pytest.raises(ValueError):
                    bucket.wait_time(3)
            """),
    },
    {
        "task_id": "retry_backoff",
        "prompt": dedent("""\
            Write a Python function retry(func, attempts: int, base_delay: float, max_delay: float,
            retry_on: tuple = (Exception,), sleep=time.sleep) that calls func() and returns its
            result.

            If func raises an exception that is an instance of one of the retry_on types, wait
            and call it again, up to attempts calls in total. The wait before retry number n
            (n = 1 for the first retry) is base_delay * 2 ** (n - 1), capped at max_delay, and is
            done by calling sleep(seconds). If the last allowed call also fails, re-raise that
            last exception, without sleeping after it. An exception that is not in retry_on is
            raised at once, without sleeping. Raise ValueError if attempts < 1."""),
        "test": dedent("""\
            import pytest
            from solution import retry

            def flaky(failures, exc=ConnectionError):
                calls = {'n': 0}
                def f():
                    calls['n'] += 1
                    if calls['n'] <= failures:
                        raise exc(f"fail {calls['n']}")
                    return 'ok'
                return f, calls

            def test_succeeds_after_retries():
                sleeps = []
                f, calls = flaky(3)
                assert retry(f, 5, 0.1, 10, sleep=sleeps.append) == 'ok'
                assert calls['n'] == 4
                assert sleeps == pytest.approx([0.1, 0.2, 0.4])

            def test_delay_is_capped():
                sleeps = []
                f, _ = flaky(5)
                assert retry(f, 6, 1, 3, sleep=sleeps.append) == 'ok'
                assert sleeps == [1, 2, 3, 3, 3]

            def test_exhausted_reraises_last_without_final_sleep():
                sleeps = []
                f, calls = flaky(10)
                with pytest.raises(ConnectionError, match='fail 3'):
                    retry(f, 3, 1, 100, sleep=sleeps.append)
                assert calls['n'] == 3 and sleeps == [1, 2]

            def test_non_retryable_raises_at_once():
                sleeps = []
                f, calls = flaky(1, KeyError)
                with pytest.raises(KeyError):
                    retry(f, 5, 1, 10, retry_on=(ConnectionError,), sleep=sleeps.append)
                assert calls['n'] == 1 and sleeps == []

            def test_subclass_is_retried():
                sleeps = []
                f, _ = flaky(1, ConnectionRefusedError)
                assert retry(f, 2, 0.5, 1, retry_on=(ConnectionError,), sleep=sleeps.append) == 'ok'
                assert sleeps == [0.5]

            def test_edges():
                sleeps = []
                assert retry(lambda: 5, 1, 1, 1, sleep=sleeps.append) == 5 and sleeps == []
                with pytest.raises(ValueError):
                    retry(lambda: 5, 0, 1, 1, sleep=sleeps.append)
            """),
    },
    {
        "task_id": "build_order",
        "prompt": dedent("""\
            Write a Python function build_order(deps: dict[str, list[str]]) -> list[str]. deps
            maps each target to the targets it depends on. Return every target, including ones
            that appear only as a dependency, ordered so that each target comes after all of its
            dependencies. Whenever several targets are ready at the same time, take the
            alphabetically smallest one first, so the result is deterministic. Duplicate
            dependencies are allowed. Raise ValueError if there is a cycle, including a target
            that depends on itself."""),
        "test": dedent("""\
            import pytest
            from solution import build_order

            def test_order():
                assert build_order({'app': ['lib', 'utils'], 'lib': ['utils'], 'utils': []}) == ['utils', 'lib', 'app']
                assert build_order({'b': [], 'a': [], 'c': []}) == ['a', 'b', 'c']
                assert build_order({'z': ['y'], 'x': []}) == ['x', 'y', 'z']
                assert build_order({'d': ['b', 'c'], 'b': ['a'], 'c': ['a']}) == ['a', 'b', 'c', 'd']
                assert build_order({'b': [], 'a': ['c'], 'c': []}) == ['b', 'c', 'a']
                assert build_order({'c': ['a', 'a']}) == ['a', 'c']
                assert build_order({}) == []

            @pytest.mark.parametrize('deps', [{'a': ['b'], 'b': ['a']}, {'a': ['a']},
                                              {'a': ['b'], 'b': ['c'], 'c': ['a'], 'd': []}])
            def test_cycles(deps):
                with pytest.raises(ValueError):
                    build_order(deps)
            """),
    },
    {
        "task_id": "json_diff",
        "prompt": dedent("""\
            Write a Python function diff(old, new) -> list[tuple] that reports the differences
            between two JSON-like values (dicts with string keys, lists, str, int, float, bool,
            None).

            Walk both values together. When both are dicts, compare key by key in sorted key
            order. When both are lists, compare index by index in ascending order. Otherwise, if
            the values differ, that is one change. Values are compared with ==, except that a
            bool never equals a non-bool, so 1 and True differ.

            Report each difference, in the order the walk finds it, as one of:
            ('added', path, new_value), ('removed', path, old_value) or
            ('changed', path, old_value, new_value).
            A path is a tuple of the dict keys and list indexes from the root, so the root itself
            is (). A value whose type changes, such as a dict becoming a list, is a single
            'changed' entry at its path. Identical inputs give []."""),
        "test": dedent("""\
            from solution import diff

            def test_diff():
                assert diff({'a': 1}, {'a': 1}) == []
                assert diff(None, None) == []
                assert diff(1, 2) == [('changed', (), 1, 2)]
                assert diff({'a': 1, 'b': 2}, {'a': 1, 'b': 3, 'c': 4}) == [
                    ('changed', ('b',), 2, 3), ('added', ('c',), 4)]
                assert diff({'z': 1, 'a': 1}, {}) == [('removed', ('a',), 1), ('removed', ('z',), 1)]

            def test_nested_lists():
                assert diff({'a': {'x': [1, 2, 3]}}, {'a': {'x': [1, 5]}}) == [
                    ('changed', ('a', 'x', 1), 2, 5), ('removed', ('a', 'x', 2), 3)]
                assert diff([1], [1, {'k': None}]) == [('added', (1,), {'k': None})]

            def test_type_change_and_bool():
                assert diff({'a': {'b': 1}}, {'a': [1]}) == [('changed', ('a',), {'b': 1}, [1])]
                assert diff({'flag': 1}, {'flag': True}) == [('changed', ('flag',), 1, True)]
                assert diff([0], [False]) == [('changed', (0,), 0, False)]
            """),
    },
    {
        "task_id": "parse_query",
        "prompt": dedent("""\
            Write a Python function parse_query(qs: str) -> dict[str, list[str]] that parses a
            URL query string such as 'a=1&b=x+y&a=2'. A leading '?' is ignored. Split on '&' and
            skip empty segments. In each segment the key is the text before the first '=' and
            the value is everything after it, or '' if there is no '='. Decode both key and
            value: '+' becomes a space, then %XX escapes are decoded as UTF-8 bytes. A '%' not
            followed by two hex digits is kept as it is. Repeated keys collect their values in
            order, and blank values are kept."""),
        "test": dedent("""\
            from solution import parse_query

            def test_parse_query():
                assert parse_query('a=1&b=x+y&a=2') == {'a': ['1', '2'], 'b': ['x y']}
                assert parse_query('?q=caf%C3%A9') == {'q': ['café']}
                assert parse_query('x=&y&&z=%2B1') == {'x': [''], 'y': [''], 'z': ['+1']}
                assert parse_query('') == {}
                assert parse_query('?') == {}
                assert parse_query('k=a=b') == {'k': ['a=b']}
                assert parse_query('p=100%&r=%zz') == {'p': ['100%'], 'r': ['%zz']}
                assert parse_query('na%20me=v') == {'na me': ['v']}
            """),
    },

    # ── Mini projects: several classes working together in one module ──
    {
        "task_id": "url_shortener",
        "prompt": dedent("""\
            Build a small URL shortener as one Python module with three parts.

            1. class CodeTakenError(ValueError).

            2. class ShortenerService, an in-memory service:
            - shorten(url: str, custom_code: str | None = None) -> str returns a short code.
              url must be a str matching http:// or https:// followed by one or more
              non-whitespace characters, with nothing else; otherwise raise ValueError (this
              includes None). Without custom_code, the code is generated: base62 of a counter
              that starts at 1, using the alphabet 0-9 then a-z then A-Z, so the first codes are
              '1', '2', ... and the 62nd is '10'. A generated code skips any code already in use
              or ever used, including custom codes. Shortening a URL that already has a live
              generated code, without custom_code, returns that same code. With custom_code, it
              must be 3 to 20 characters of letters, digits, '-' or '_' (otherwise ValueError),
              and if it is already in use or was ever used, raise CodeTakenError.
            - resolve(code) -> str returns the URL and counts one visit. Raise KeyError for an
              unknown or deleted code.
            - stats(code) -> dict returns {"url": url, "visits": n} and does not count a visit.
              Raise KeyError for an unknown or deleted code.
            - delete(code) removes the code; raise KeyError if it is unknown or already deleted.
              Deleted codes are never reused.

            3. class ShortenerAPI with __init__(self, service=None), which creates a
            ShortenerService if none is given, and handle(self, method, path, body=None) ->
            tuple returning (status_code, response_body):
            - POST /shorten with body {"url": ..., "code": optional custom code} returns 201 and
              {"code": code, "url": url}. Return 400 and {"error": message} if the body is not a
              dict, lacks "url", has any other field, or the service raises ValueError; return
              409 and {"error": message} on CodeTakenError.
            - GET /<code> returns 302 and {"location": url} and counts a visit.
            - GET /stats/<code> returns 200 and the stats dict.
            - DELETE /<code> returns 204 and None.
            - Unknown or deleted codes return 404 and {"error": message}. Any other method on
              these paths returns 405 and {"error": message}. Any other path returns 404."""),
        "test": dedent("""\
            import pytest
            from solution import ShortenerService, ShortenerAPI, CodeTakenError

            def test_generated_codes_and_dedupe():
                s = ShortenerService()
                assert s.shorten('https://a.com') == '1'
                assert s.shorten('http://b.com/x?y=1') == '2'
                assert s.shorten('https://a.com') == '1'
                codes = [s.shorten(f'https://e.com/{i}') for i in range(60)]
                assert codes[-1] == '10'

            def test_generated_codes_skip_custom_codes():
                s = ShortenerService()
                s.shorten('https://custom.com', '100')
                codes = [s.shorten(f'https://e.com/{i}') for i in range(3844)]
                assert '100' not in codes
                assert codes[-1] == '101'

            def test_custom_codes():
                s = ShortenerService()
                assert s.shorten('https://a.com', 'my-link_1') == 'my-link_1'
                assert s.shorten('https://a.com') == '1'
                with pytest.raises(CodeTakenError):
                    s.shorten('https://other.com', 'my-link_1')
                for bad in ['ab', 'a' * 21, 'has space', 'bad!', 5]:
                    with pytest.raises(ValueError):
                        s.shorten('https://a.com', bad)

            @pytest.mark.parametrize('url', [None, '', 'ftp://a.com', 'https://', 'http://a b',
                                             'https://a.com\\n', 'a.com', 42])
            def test_invalid_urls(url):
                with pytest.raises(ValueError):
                    ShortenerService().shorten(url)

            def test_resolve_stats_delete():
                s = ShortenerService()
                code = s.shorten('https://a.com')
                assert s.stats(code) == {'url': 'https://a.com', 'visits': 0}
                assert s.resolve(code) == 'https://a.com'
                s.resolve(code)
                assert s.stats(code) == {'url': 'https://a.com', 'visits': 2}
                s.delete(code)
                for call in (s.resolve, s.stats, s.delete):
                    with pytest.raises(KeyError):
                        call(code)
                with pytest.raises(KeyError):
                    s.resolve('nope')
                assert s.shorten('https://a.com') == '2'
                s.shorten('https://x.com', 'abc')
                s.delete('abc')
                with pytest.raises(CodeTakenError):
                    s.shorten('https://y.com', 'abc')

            def test_api():
                api = ShortenerAPI()
                assert api.handle('POST', '/shorten', {'url': 'https://a.com'}) == (201, {'code': '1', 'url': 'https://a.com'})
                assert api.handle('POST', '/shorten', {'url': 'https://b.com', 'code': 'bee'}) == (201, {'code': 'bee', 'url': 'https://b.com'})
                assert api.handle('GET', '/1') == (302, {'location': 'https://a.com'})
                assert api.handle('GET', '/stats/1') == (200, {'url': 'https://a.com', 'visits': 1})
                assert api.handle('DELETE', '/bee') == (204, None)

            def _is_error(result, status):
                code, body = result
                return code == status and isinstance(body, dict) and 'error' in body

            def test_api_errors():
                api = ShortenerAPI()
                api.handle('POST', '/shorten', {'url': 'https://a.com', 'code': 'taken'})
                assert _is_error(api.handle('POST', '/shorten', {'url': 'https://b.com', 'code': 'taken'}), 409)
                for body in [None, 'x', {}, {'url': 'nope'}, {'url': 'https://a.com', 'extra': 1}, {'url': 'https://a.com', 'code': 'x'}]:
                    assert _is_error(api.handle('POST', '/shorten', body), 400), body
                assert _is_error(api.handle('GET', '/missing'), 404)
                assert _is_error(api.handle('GET', '/stats/missing'), 404)
                assert _is_error(api.handle('DELETE', '/missing'), 404)
                assert _is_error(api.handle('GET', '/a/b/c'), 404)
                assert _is_error(api.handle('GET', '/shorten'), 405)
                assert _is_error(api.handle('PUT', '/taken'), 405)
                api.handle('DELETE', '/taken')
                assert _is_error(api.handle('GET', '/taken'), 404)

            def test_api_uses_the_given_service():
                service = ShortenerService()
                api = ShortenerAPI(service)
                api.handle('POST', '/shorten', {'url': 'https://a.com'})
                assert service.stats('1') == {'url': 'https://a.com', 'visits': 0}
            """),
    },
    {
        "task_id": "kv_store_transactions",
        "prompt": dedent("""\
            Build an in-memory key-value store with nested transactions: a Python class KVStore.

            - set(key, value) stores value under key. value must not be None (raise ValueError).
            - get(key) returns the value, or None if the key is missing.
            - delete(key) removes the key; raise KeyError if it is missing.
            - count(value) -> int returns how many keys currently hold a value equal to value.
            - snapshot() -> dict returns a copy of all current key/value pairs.
            - begin() opens a new transaction, nested inside any already open.
            - rollback() discards every change made in the innermost open transaction and
              closes it.
            - commit() closes the innermost open transaction and keeps its changes: they become
              part of the enclosing transaction, or permanent if there is none.
            - commit() or rollback() with no open transaction raises RuntimeError.

            Reads (get, count, snapshot) always see the current state, including changes made in
            open transactions. Rolling back must restore keys deleted in that transaction and
            remove keys created in it."""),
        "test": dedent("""\
            import pytest
            from solution import KVStore

            def test_basic():
                kv = KVStore()
                assert kv.get('a') is None
                kv.set('a', 1)
                kv.set('b', 1)
                assert kv.get('a') == 1 and kv.count(1) == 2
                kv.delete('a')
                assert kv.get('a') is None and kv.count(1) == 1
                with pytest.raises(KeyError):
                    kv.delete('a')
                with pytest.raises(ValueError):
                    kv.set('c', None)

            def test_rollback_and_nesting():
                kv = KVStore()
                kv.set('a', 1)
                kv.begin()
                kv.set('a', 2)
                kv.begin()
                kv.set('a', 3)
                kv.set('new', 'x')
                assert kv.get('a') == 3
                kv.rollback()
                assert kv.get('a') == 2 and kv.get('new') is None
                kv.commit()
                assert kv.get('a') == 2
                with pytest.raises(RuntimeError):
                    kv.rollback()
                with pytest.raises(RuntimeError):
                    kv.commit()

            def test_inner_commit_still_rolled_back_by_outer():
                kv = KVStore()
                kv.begin()
                kv.begin()
                kv.set('b', 5)
                kv.commit()
                assert kv.get('b') == 5
                kv.rollback()
                assert kv.get('b') is None

            def test_delete_inside_transactions():
                kv = KVStore()
                kv.set('c', 1)
                kv.begin()
                kv.delete('c')
                assert kv.get('c') is None and kv.count(1) == 0
                with pytest.raises(KeyError):
                    kv.delete('c')
                kv.rollback()
                assert kv.get('c') == 1
                kv.begin()
                kv.set('d', 1)
                kv.delete('d')
                kv.commit()
                assert kv.get('d') is None
                assert kv.snapshot() == {'c': 1}

            def test_count_and_snapshot_see_open_transactions():
                kv = KVStore()
                kv.set('x', 'v')
                kv.set('y', 'v')
                kv.begin()
                kv.set('y', 'w')
                assert kv.count('v') == 1
                assert kv.snapshot() == {'x': 'v', 'y': 'w'}
                kv.rollback()
                assert kv.count('v') == 2

            def test_snapshot_is_a_copy():
                kv = KVStore()
                kv.set('k', 1)
                snap = kv.snapshot()
                snap['z'] = 2
                snap['k'] = 99
                assert kv.get('z') is None and kv.get('k') == 1
            """),
    },
]
