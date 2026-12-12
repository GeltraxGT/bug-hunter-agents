"""Seeded buggy target modules plus independent oracles.

Each target is a toy implementation with real, reachable seeded bugs.
Oracles are independent of the buggy code: the ``csv`` and ``datetime``
stdlib modules, an ``OrderedDict`` LRU model, a from-scratch correct
interval merge, and round-trip identity for the codec.

Inputs are JSON-able values. Hunters only ever execute these targets.
"""

from __future__ import annotations

import copy
import csv
import datetime
import io
import random
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Target:
    id: str
    description: str
    stateful: bool
    known_signatures: tuple[str, ...]
    _run: Callable
    _oracle: Callable
    _classify: Callable
    _random_input: Callable
    _boundary_inputs: Callable
    _mutate: Callable
    _validate: Callable = lambda inputs: True

    def run(self, inputs):
        """Execute the seeded (buggy) implementation."""
        return self._run(copy.deepcopy(inputs))

    def oracle(self, inputs, output) -> bool:
        """True when ``output`` is correct for ``inputs``."""
        return bool(self._oracle(copy.deepcopy(inputs), copy.deepcopy(output)))

    def classify(self, inputs, output, exc) -> str:
        """Failure signature for a failing execution."""
        return self._classify(copy.deepcopy(inputs), copy.deepcopy(output), exc)

    def random_input(self, rng: random.Random):
        return self._random_input(rng)

    def boundary_inputs(self) -> list:
        return copy.deepcopy(self._boundary_inputs())

    def mutate(self, rng: random.Random, inputs):
        """One mutation step; never mutates ``inputs`` in place."""
        return self._mutate(rng, copy.deepcopy(inputs))

    def validate(self, inputs) -> bool:
        """True when ``inputs`` is in this target's input domain.

        Extra to the contract API; the minimiser uses it to keep
        shrunk inputs in-domain (e.g. interval start <= end).
        """
        try:
            return bool(self._validate(copy.deepcopy(inputs)))
        except Exception:
            return False


def _exc_signature(exc) -> str:
    return f"exception:{type(exc).__name__}"


# ---------------------------------------------------------------------------
# 1. Interval merge
#    Bugs: touching intervals are not merged (strict <), and a nested
#    interval shrinks the merged end (end assigned instead of max).
# ---------------------------------------------------------------------------

def _interval_run(intervals):
    if not intervals:
        return []
    ordered = sorted(([int(s), int(e)] for s, e in intervals), key=lambda p: p[0])
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        cur = merged[-1]
        if start < cur[1]:  # BUG: touching (start == cur end) not merged
            cur[1] = end  # BUG: nested interval shrinks the end
        else:
            merged.append([start, end])
    return merged


def _interval_oracle(intervals, output) -> bool:
    expected = []
    for start, end in sorted(([int(s), int(e)] for s, e in intervals),
                              key=lambda p: (p[0], p[1])):
        if expected and start <= expected[-1][1]:
            expected[-1][1] = max(expected[-1][1], end)
        else:
            expected.append([start, end])
    return [list(p) for p in output] == expected


def _interval_classify(intervals, output, exc) -> str:
    if exc is not None:
        return _exc_signature(exc)
    # Coverage loss means a nested interval shrank a merged end.
    for start, end in intervals:
        if not any(o[0] <= start and end <= o[1] for o in output):
            return "nested-shrinks-end"
    for prev, nxt in zip(output, output[1:]):
        if prev[1] == nxt[0]:
            return "touching-not-merged"
    return "nested-shrinks-end"


def _interval_random(rng):
    out = []
    for _ in range(rng.randrange(0, 7)):
        start = rng.randrange(-5, 11)
        out.append([start, start + rng.randrange(0, 7)])
    return out


def _interval_boundary():
    return [
        [],
        [[0, 1]],
        [[0, 2], [5, 7]],                 # disjoint control
        [[0, 1], [1, 2]],                 # touching -> bug
        [[0, 10], [2, 3]],                # nested -> bug
        [[0, 3], [1, 2], [2, 5]],         # nested then extend
        [[2, 4], [2, 4]],                 # duplicate
        [[5, 5], [5, 5]],                 # zero-length touching
        [[-3, -1], [-1, 4]],              # touching, negatives
        [[0, 5], [1, 2], [10, 20]],       # nested in first component
        [[3, 6], [0, 3]],                 # unsorted touching
        [[0, 1], [2, 3], [4, 5]],         # all disjoint control
    ]


def _interval_mutate(rng, intervals):
    intervals = [list(p) for p in intervals]
    action = rng.randrange(6)
    if action == 0 or not intervals:
        start = rng.randrange(-5, 11)
        intervals.append([start, start + rng.randrange(0, 7)])
    elif action == 1 and intervals:
        # Add an interval touching an existing end.
        base = rng.choice(intervals)
        intervals.append([base[1], base[1] + rng.randrange(0, 4)])
    elif action == 2 and intervals:
        # Add an interval nested inside an existing one.
        base = rng.choice(intervals)
        start = rng.randrange(base[0], base[1] + 1) if base[1] > base[0] else base[0]
        intervals.append([start, rng.randrange(start, base[1] + 1)])
    elif action == 3 and len(intervals) > 1:
        intervals.pop(rng.randrange(len(intervals)))
    elif action == 4 and intervals:
        intervals.append(list(rng.choice(intervals)))
    elif intervals:
        pair = rng.choice(intervals)
        pair[rng.randrange(2)] += rng.choice([-2, -1, 1, 2])
        if pair[0] > pair[1]:
            pair[0], pair[1] = pair[1], pair[0]
    rng.shuffle(intervals)
    return intervals


# ---------------------------------------------------------------------------
# 2. CSV line parsing
#    Bugs: escaped quotes ("") inside a quoted field are not honoured,
#    and empty fields are dropped. Oracle: stdlib csv module.
# ---------------------------------------------------------------------------

def _csv_run(line):
    fields, cur, in_quotes = [], "", False
    for ch in line:
        if ch == '"':
            in_quotes = not in_quotes  # BUG: "" escape toggles twice
        elif ch == "," and not in_quotes:
            if cur:  # BUG: empty fields dropped
                fields.append(cur)
            cur = ""
        else:
            cur += ch
    if cur:  # BUG: trailing empty field dropped
        fields.append(cur)
    return fields


def _csv_fields(line):
    # An empty line is one empty field; csv.reader yields no rows for it.
    return next(csv.reader(io.StringIO(line)), [""])


def _csv_oracle(line, output) -> bool:
    return list(output) == _csv_fields(line)


def _csv_classify(line, output, exc) -> str:
    if exc is not None:
        return _exc_signature(exc)
    fields = _csv_fields(line)
    if any('"' in f for f in fields):
        return "escaped-quote"
    return "empty-field-dropped"


_CSV_POOL = ["a", "b", "xy", "", "x,y", 'say "hi"', " ", "42", 'a"b', ""]


def _csv_encode(fields) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow(fields)
    return buf.getvalue()


def _csv_random(rng):
    return _csv_encode([rng.choice(_CSV_POOL)
                        for _ in range(rng.randrange(1, 5))])


def _csv_boundary():
    return [
        "a,b,c",                    # control
        '"x,y",z',                  # quoted comma control
        "a,,c",                     # empty middle field -> bug
        "a,b,",                     # trailing empty -> bug
        ",a",                       # leading empty -> bug
        '"a""b",c',                 # escaped quote -> bug
        '""""',                     # field is a single quote -> bug
        "",                         # one empty field -> bug
        '"say ""hi""",ok',          # escaped quotes -> bug
        "single",                   # control
        ",,",                       # three empty fields -> bug
    ]


def _csv_mutate(rng, line):
    try:
        fields = _csv_fields(line)
    except Exception:
        fields = ["a"]
    action = rng.randrange(6)
    if action == 0:
        fields.insert(rng.randrange(len(fields) + 1), "")
    elif action == 1:
        fields.insert(rng.randrange(len(fields) + 1), rng.choice(['a"b', '"', 'x"y"z']))
    elif action == 2 and len(fields) > 1:
        fields.pop(rng.randrange(len(fields)))
    elif action == 3:
        fields.append(rng.choice(_CSV_POOL))
    elif action == 4 and fields:
        i = rng.randrange(len(fields))
        fields[i] = fields[i] + rng.choice(["", "q", ",", '"'])
    elif fields:
        fields.insert(rng.randrange(len(fields) + 1), rng.choice(fields))
    return _csv_encode(fields)


# ---------------------------------------------------------------------------
# 3. LRU cache (stateful, op-sequence inputs)
#    Bugs: get does not promote to most-recently-used, and put on an
#    existing key keeps the stale value. Oracle: OrderedDict model.
# ---------------------------------------------------------------------------

def _lru_run(inputs):
    capacity, ops = inputs["capacity"], inputs["ops"]
    cache: dict = {}
    out = []
    for op in ops:
        if op[0] == "put":
            _, key, value = op
            if key in cache:
                continue  # BUG: stale value kept, no promotion
            if len(cache) >= capacity:
                cache.pop(next(iter(cache)))
            cache[key] = value
        else:
            out.append(cache.get(op[1]))  # BUG: get does not promote
    return out


def _lru_model(inputs, *, promote_on_get=True, update_on_put=True):
    capacity, ops = inputs["capacity"], inputs["ops"]
    cache: OrderedDict = OrderedDict()
    out = []
    for op in ops:
        if op[0] == "put":
            _, key, value = op
            if key in cache:
                if update_on_put:
                    cache[key] = value
                    cache.move_to_end(key)
                continue
            if len(cache) >= capacity:
                cache.popitem(last=False)
            cache[key] = value
        else:
            if op[1] in cache:
                out.append(cache[op[1]])
                if promote_on_get:
                    cache.move_to_end(op[1])
            else:
                out.append(None)
    return out


def _lru_oracle(inputs, output) -> bool:
    return list(output) == _lru_model(inputs)


def _lru_classify(inputs, output, exc) -> str:
    if exc is not None:
        return _exc_signature(exc)
    # Attribute by which single-bug variant reproduces the output.
    if list(output) == _lru_model(inputs, promote_on_get=False):
        return "get-no-promote"
    if list(output) == _lru_model(inputs, update_on_put=False):
        return "put-update-stale"
    # Both bugs interacted; attribute to the put-update if one occurred.
    seen = set()
    for op in inputs["ops"]:
        if op[0] == "put":
            if op[1] in seen:
                return "put-update-stale"
            seen.add(op[1])
    return "get-no-promote"


_LRU_KEYS = ["a", "b", "c", "d"]


def _lru_random_op(rng):
    if rng.random() < 0.55:
        return ["put", rng.choice(_LRU_KEYS), rng.randrange(0, 10)]
    return ["get", rng.choice(_LRU_KEYS)]


def _lru_random(rng):
    return {"capacity": rng.randrange(1, 4),
            "ops": [_lru_random_op(rng) for _ in range(rng.randrange(1, 13))]}


def _lru_boundary():
    return [
        {"capacity": 2, "ops": [["put", "a", 1], ["get", "a"]]},  # control
        {"capacity": 2, "ops": [["put", "a", 1], ["put", "b", 2],
                                ["get", "a"], ["put", "c", 3],
                                ["get", "a"], ["get", "b"]]},  # get-no-promote
        {"capacity": 2, "ops": [["put", "a", 1], ["put", "a", 2],
                                ["get", "a"]]},  # put-update-stale
        {"capacity": 1, "ops": [["put", "a", 1], ["put", "b", 2],
                                ["get", "a"], ["get", "b"]]},  # control eviction
        {"capacity": 3, "ops": [["put", "a", 1], ["put", "b", 2],
                                ["put", "c", 3], ["get", "a"],
                                ["put", "d", 4], ["get", "a"],
                                ["get", "b"]]},  # get-no-promote
        {"capacity": 2, "ops": [["get", "x"]]},  # miss control
        {"capacity": 2, "ops": [["put", "a", 1], ["put", "b", 2],
                                ["put", "b", 9], ["get", "b"]]},  # stale
    ]


def _lru_mutate(rng, inputs):
    ops = [list(op) for op in inputs["ops"]]
    capacity = inputs["capacity"]
    action = rng.randrange(7)
    if action == 0 or not ops:
        ops.insert(rng.randrange(len(ops) + 1), _lru_random_op(rng))
    elif action == 1 and len(ops) > 1:
        ops.pop(rng.randrange(len(ops)))
    elif action == 2 and ops:
        op = rng.choice(ops)
        op[1] = rng.choice(_LRU_KEYS)
    elif action == 3:
        puts = [op for op in ops if op[0] == "put"]
        if puts:
            rng.choice(puts)[2] = rng.randrange(0, 10)
    elif action == 4:
        capacity = max(1, min(4, capacity + rng.choice([-1, 1])))
    elif action == 5 and ops:
        ops.insert(rng.randrange(len(ops) + 1), list(rng.choice(ops)))
    elif ops:
        i = rng.randrange(len(ops))
        ops[i] = _lru_random_op(rng)
    return {"capacity": capacity, "ops": ops}


# ---------------------------------------------------------------------------
# 4. Date arithmetic (add N days)
#    Bugs: leap year is "divisible by 4" only (1900/2100 treated as
#    leap), and month rollover forgets to adjust the year.
#    Oracle: datetime.
# ---------------------------------------------------------------------------

def _days_in_month(year, month):
    if month == 2:
        return 29 if year % 4 == 0 else 28  # BUG: century years
    return [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]


def _date_run(inputs):
    year, month, day = (int(p) for p in inputs["date"].split("-"))
    days = int(inputs["days"])
    step = 1 if days >= 0 else -1
    for _ in range(abs(days)):
        day += step
        if day > _days_in_month(year, month):
            day, month = 1, month + 1
            if month > 12:
                month = 1  # BUG: year not incremented
        elif day < 1:
            month -= 1
            if month < 1:
                month = 12  # BUG: year not decremented
            day = _days_in_month(year, month)
    return f"{year:04d}-{month:02d}-{day:02d}"


def _date_oracle(inputs, output) -> bool:
    start = datetime.date.fromisoformat(inputs["date"])
    expected = start + datetime.timedelta(days=int(inputs["days"]))
    return output == expected.isoformat()


def _date_classify(inputs, output, exc) -> str:
    if exc is not None:
        return _exc_signature(exc)
    start = datetime.date.fromisoformat(inputs["date"])
    expected = start + datetime.timedelta(days=int(inputs["days"]))
    if expected.year != start.year:
        return "year-rollover"
    return "century-leap"


_DATE_YEARS = [1899, 1900, 1999, 2000, 2023, 2024, 2099, 2100]


def _date_random(rng):
    year = rng.choice(_DATE_YEARS)
    month = rng.randrange(1, 13)
    day = rng.randrange(1, 29)
    start = datetime.date(year, month, day)
    return {"date": start.isoformat(),
            "days": rng.choice([rng.randrange(-40, 41),
                                rng.randrange(-400, 401)])}


def _date_boundary():
    return [
        {"date": "2024-02-28", "days": 1},    # true leap control
        {"date": "1900-02-28", "days": 1},    # century-leap -> bug
        {"date": "2100-02-28", "days": 1},    # century-leap -> bug
        {"date": "2023-12-31", "days": 1},    # year-rollover -> bug
        {"date": "2024-01-01", "days": -1},   # year-rollover -> bug
        {"date": "2023-06-15", "days": 10},   # control
        {"date": "2000-02-28", "days": 1},    # div-400 leap control
        {"date": "1900-03-01", "days": -1},   # century-leap backwards
        {"date": "2023-01-31", "days": 1},    # month rollover control
    ]


def _date_mutate(rng, inputs):
    start = datetime.date.fromisoformat(inputs["date"])
    days = int(inputs["days"])
    action = rng.randrange(5)
    if action == 0:
        days += rng.choice([-30, -7, -1, 1, 7, 30, 365])
    elif action == 1:
        start += datetime.timedelta(days=rng.choice([-60, -31, -1, 1, 31, 60]))
    elif action == 2:
        # Jump to a February boundary of an interesting year.
        start = datetime.date(rng.choice(_DATE_YEARS), 2, rng.choice([27, 28]))
        days = rng.choice([-2, -1, 1, 2, 3])
    elif action == 3:
        start = datetime.date(rng.choice(_DATE_YEARS),
                              rng.choice([1, 12]), rng.choice([1, 28, 31])
                              if rng.random() < 0.5 else 1)
        days = rng.choice([-2, -1, 1, 2, 40])
    else:
        days = rng.choice([0, 1, -1, 28, 29, 30, 31, 365, -365])
    return {"date": start.isoformat(), "days": days}


# ---------------------------------------------------------------------------
# 5. Run-length codec (round trip)
#    Bugs: runs longer than 9 are truncated to 9, and a trailing
#    singleton run is dropped. Oracle: round-trip identity.
# ---------------------------------------------------------------------------

def _rle_run(text):
    if not text:
        return ""
    encoded = []
    char, count = text[0], 1
    for ch in text[1:]:
        if ch == char:
            count += 1
        else:
            encoded.append((char, min(count, 9)))  # BUG: cap at 9
            char, count = ch, 1
    if count > 1:  # BUG: trailing singleton dropped
        encoded.append((char, min(count, 9)))
    return "".join(ch * n for ch, n in encoded)


def _rle_oracle(text, output) -> bool:
    return output == text


def _rle_classify(text, output, exc) -> str:
    if exc is not None:
        return _exc_signature(exc)
    run = 1
    for prev, ch in zip(text, text[1:]):
        run = run + 1 if ch == prev else 1
        if run > 9:
            return "long-run-truncated"
    return "trailing-singleton-dropped"


def _rle_random(rng):
    parts = []
    for _ in range(rng.randrange(0, 6)):
        parts.append(rng.choice("abc") *
                     rng.choice([1, 1, 2, 3, 5, 9, 10, 12]))
    return "".join(parts)


def _rle_boundary():
    return [
        "",                    # control
        "aaabbb",              # control
        "a",                   # trailing singleton -> bug
        "aaab",                # trailing singleton -> bug
        "a" * 10,              # long run -> bug
        "a" * 9,               # boundary control
        "b" * 12 + "cc",       # long run -> bug
        "abc",                 # singletons -> bug
        "aa",                  # control
    ]


def _rle_mutate(rng, text):
    action = rng.randrange(6)
    if action == 0 or not text:
        i = rng.randrange(len(text) + 1)
        return text[:i] + rng.choice("abc") + text[i:]
    if action == 1:
        i = rng.randrange(len(text))
        return text[:i] + text[i] * rng.choice([1, 3, 8]) + text[i:]
    if action == 2 and len(text) > 1:
        i = rng.randrange(len(text))
        return text[:i] + text[i + 1:]
    if action == 3:
        return text + rng.choice("abc") * rng.choice([1, 2, 10])
    if action == 4:
        i = rng.randrange(len(text))
        return text[:i] + rng.choice("abc") + text[i + 1:]
    i = rng.randrange(len(text))
    return text[:i] + text[i:] + text[:i] if i else text + text


# ---------------------------------------------------------------------------
# Input-domain validators (used by the minimiser)
# ---------------------------------------------------------------------------

def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _interval_validate(intervals) -> bool:
    return isinstance(intervals, list) and all(
        isinstance(p, list) and len(p) == 2
        and _is_int(p[0]) and _is_int(p[1]) and p[0] <= p[1]
        for p in intervals)


def _csv_validate(line) -> bool:
    # Canonical csv.writer encoding; "" is the alias for one empty field
    # (whose canonical encoding is '""').
    return isinstance(line, str) and (
        line == "" or _csv_encode(_csv_fields(line)) == line)


def _lru_validate(inputs) -> bool:
    if not isinstance(inputs, dict):
        return False
    if not (_is_int(inputs.get("capacity")) and inputs["capacity"] >= 1):
        return False
    ops = inputs.get("ops")
    if not isinstance(ops, list):
        return False
    for op in ops:
        if not isinstance(op, list) or not op:
            return False
        if op[0] == "put":
            if len(op) != 3 or not (isinstance(op[1], str) and op[1]) \
                    or not _is_int(op[2]):
                return False
        elif op[0] == "get":
            if len(op) != 2 or not (isinstance(op[1], str) and op[1]):
                return False
        else:
            return False
    return True


def _date_validate(inputs) -> bool:
    if not isinstance(inputs, dict) or not _is_int(inputs.get("days")):
        return False
    start = datetime.date.fromisoformat(inputs["date"])
    if not 1800 <= start.year <= 2200:
        return False
    start + datetime.timedelta(days=inputs["days"])  # range check
    return True


def _rle_validate(text) -> bool:
    return isinstance(text, str) and all(c in "abc" for c in text)



def all_targets() -> list[Target]:
    """Fresh instances of every seeded target."""
    return [
        Target(
            id="interval-merge",
            description="Merge overlapping intervals (touching/nested bugs)",
            stateful=False,
            known_signatures=("touching-not-merged", "nested-shrinks-end"),
            _run=_interval_run, _oracle=_interval_oracle,
            _classify=_interval_classify, _random_input=_interval_random,
            _boundary_inputs=_interval_boundary, _mutate=_interval_mutate,
            _validate=_interval_validate,
        ),
        Target(
            id="csv-line",
            description="Parse one CSV line (escaped-quote/empty-field bugs)",
            stateful=False,
            known_signatures=("escaped-quote", "empty-field-dropped"),
            _run=_csv_run, _oracle=_csv_oracle,
            _classify=_csv_classify, _random_input=_csv_random,
            _boundary_inputs=_csv_boundary, _mutate=_csv_mutate,
            _validate=_csv_validate,
        ),
        Target(
            id="lru-cache",
            description="LRU cache op sequences (get-promote/put-update bugs)",
            stateful=True,
            known_signatures=("get-no-promote", "put-update-stale"),
            _run=_lru_run, _oracle=_lru_oracle,
            _classify=_lru_classify, _random_input=_lru_random,
            _boundary_inputs=_lru_boundary, _mutate=_lru_mutate,
            _validate=_lru_validate,
        ),
        Target(
            id="date-arithmetic",
            description="Add days to a date (century-leap/year-rollover bugs)",
            stateful=False,
            known_signatures=("century-leap", "year-rollover"),
            _run=_date_run, _oracle=_date_oracle,
            _classify=_date_classify, _random_input=_date_random,
            _boundary_inputs=_date_boundary, _mutate=_date_mutate,
            _validate=_date_validate,
        ),
        Target(
            id="rle-codec",
            description="Run-length codec round trip (long-run/trailing bugs)",
            stateful=False,
            known_signatures=("long-run-truncated",
                              "trailing-singleton-dropped"),
            _run=_rle_run, _oracle=_rle_oracle,
            _classify=_rle_classify, _random_input=_rle_random,
            _boundary_inputs=_rle_boundary, _mutate=_rle_mutate,
            _validate=_rle_validate,
        ),
    ]
