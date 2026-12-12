"""P37-C1. Независимая сверка числа векторов до проверки кассы.

Оригиналы A3 только для чтения. Отдельный локальный JSON содержит все
положительные покупки native как [[ID, целое количество], ...] по ID.
Окно сценариев, оценки F/H/J и данные после сигнала не используются.
"""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from math import comb
from pathlib import Path
from random import Random


A3_SHA256 = {
    "attempt.json": "b6354878aeaf59ca31bec825d2a25f5bd9362aebd1de59c191530c6edc7a3564",
    "first-decision.json": "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44",
    "common-book.json": "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631",
    "second-decision.json": "158cb9b142292835204b2d9105b8e8c3909f178d2b91a59875b648a4c0367b07",
    "result.json": "f249f3a00d8612706447cd10ca287dbe1388372ab27b2ce2277a1539766edc90",
}
STOP = 73668
PARTIAL = 18219
VECTOR_LIMIT = 200000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def coefficients(items, top):
    """Коэффициенты произведения конечных геометрических сумм до top."""
    prev = [1] + [0] * top
    for price, cap in items:
        if not cap or price > top:
            continue
        out = prev.copy()
        cutoff = (cap + 1) * price
        for t in range(price, top + 1):
            out[t] += out[t - price]
            if t >= cutoff:
                out[t] -= prev[t - cutoff]
        prev = out
    return prev


def count(rows, stop):
    """rows в порядке ID. Строка равна (цена в центах, native, S)."""
    require(1 <= len(rows) <= 128, "name_limit")
    for p, q, s in rows:
        require(all(type(x) is int for x in (p, q, s)), "noninteger")
        require(p > 0 and q > 0 and 0 <= s <= q, "invalid row")
    t = sum(p * s for p, _, s in rows)
    require(0 < t <= 2_000_000, "target")
    delta = t // 50
    # При равных исходных номиналах сохраняется порядок ID.
    rank = sorted(range(len(rows)), key=lambda i: (rows[i][0] * rows[i][1], i))
    small = set(rank[:len(rows) // 2])
    max_s = max(p * s for p, _, s in rows)
    groups = [[], []]
    budgets = [0, 0]
    shifts = 0
    for i, (p, q, s) in enumerate(rows):
        g = int(i not in small)
        cap = min(q, max_s // p)
        groups[g].append((p, cap))
        budgets[g] += p * s
        shifts += min(cap, t // p) + 1
    require(shifts <= 10000, "support_work_limit")
    left, right = [
        coefficients(items, min(t, g + delta))
        for items, g in zip(groups, budgets, strict=True)
    ]
    # prefix[k] считает все варианты второй группы с суммой строго меньше k.
    prefix = [0]
    for v in right:
        prefix.append(prefix[-1] + v)

    def through(last):
        result = 0
        for u in range(max(0, budgets[0] - delta), len(left)):
            lo = max(0, budgets[1] - delta, t - delta - u)
            hi = min(len(right) - 1, t - u, last - u)
            if lo <= hi and left[u]:
                result += left[u] * (prefix[hi + 1] - prefix[lo])
        return result

    n = through(t)
    before, incl = through(stop - 1), through(stop)
    require(n >= 1 and 0 <= before <= incl <= n, "count invariants")
    return dict(names=len(rows), support_shifts=shifts, target_cents=t,
                allowance_cents=delta, group_budget_cents=budgets,
                stop_cents=stop, below_stop=before, at_stop=incl - before,
                above_stop=n - incl, vectors_before_cash=n,
                exceeds_vector_limit=n > VECTOR_LIMIT)


def integer(value):
    v = Fraction(str(value))
    require(v.denominator == 1, "fractional number of shares or cents")
    return v.numerator


def from_attempt(root, path):
    checked = {}
    for filename, digest in A3_SHA256.items():
        data = (root / filename).read_bytes()
        require(sha256(data).hexdigest() == digest, filename)
        if filename in ("attempt.json", "second-decision.json"):
            checked[filename] = json.loads(data, parse_float=str)
    decision = checked["second-decision.json"]
    require(decision["signal"]["day"] == "2021-07-30", "cutoff")
    raw = path.read_bytes()
    native = json.loads(raw)
    require(isinstance(native, list) and all(
        isinstance(r, list) and len(r) == 2 and isinstance(r[0], str) and r[0]
        and type(r[1]) is int and r[1] > 0 for r in native
    ), "native rows")
    names = [name for name, _ in native]
    require(names == sorted(set(names)), "ID order or duplicates")
    standard = {}
    for name, qty, _ in decision["reference"]["orders"]:
        lots = integer(qty)
        require(lots > 0 and name not in standard, "unexpected S order")
        standard[name] = lots
    require(len(standard) == 22 and standard.keys() <= set(names), "S support")
    prices = decision["signal"]["prices"]
    rows = [(integer(Fraction(str(prices[name])) * 100), q, standard.get(name, 0))
            for name, q in native]
    answer = count(rows, STOP)
    selection = decision["selection"]
    for field in ("support_shifts", "target_cents", "allowance_cents", "group_budget_cents"):
        require(selection[field] == answer[field], field)
    require(answer["group_budget_cents"] == [29062, 46073], "A3 budgets")
    require(selection["reason"] == "node_limit" and not selection["complete"]
            and selection["visited_nodes"] == 2_000_000
            and selection["enumerated_vectors"] == PARTIAL, "A3 counters")
    require(answer["below_stop"] <= PARTIAL <= answer["below_stop"] + answer["at_stop"]
            and answer["above_stop"] >= 1, "A3 prefix")
    answer.update(attempt=checked["attempt.json"]["id"], native_sha256=sha256(raw).hexdigest())
    return answer


def self_test():
    rng = Random(137)
    cases = 0
    total = 0
    for _ in range(500):
        n = rng.randrange(1, 9)
        rows = []
        for i in range(n):
            p = rng.choice([7, 7, 10, 11, 12, 14, 17, 100, 103])
            q = rng.randrange(1, 4)
            rows.append((p, q, rng.randrange(int(i == 0), q + 1)))
        # Прямое декартово произведение, без полиномиального подсчета.
        ranked = sorted(enumerate(rows), key=lambda x: (x[1][0] * x[1][1], x[0]))
        ids = [i for i, _ in ranked]
        prices = [row[0] for _, row in ranked]
        base = [rows[i][0] * rows[i][2] for i in ids]
        caps = [min(rows[i][1], max(base) // rows[i][0]) for i in ids]
        target = sum(base)
        slack = target * 2 // 100
        stop = rng.randint(target - slack, target)
        expected = [0, 0, 0]
        for qty in product(*(range(cap + 1) for cap in caps)):
            values = [x * y for x, y in zip(qty, prices, strict=True)]
            t = sum(values)
            if not target - slack <= t <= target:
                continue
            cut = n // 2
            if (abs(sum(values[:cut]) - sum(base[:cut])) <= slack
                    and abs(sum(values[cut:]) - sum(base[cut:])) <= slack):
                expected[0 if t < stop else 1 if t == stop else 2] += 1
        got = count(rows, stop)
        require(expected == [got[k] for k in ("below_stop", "at_stop", "above_stop")],
                ("self-test", rows, expected, got))
        total += sum(expected)
        cases += 1
    large = count([(1, 1, i % 2) for i in range(80)], 40)
    require(large["vectors_before_cash"] == comb(40, 20) ** 2 > 2 ** 64, "big integers")
    require(large["exceeds_vector_limit"], "vector_limit")
    return dict(cases=cases, vectors=total, large_exact=large["vectors_before_cash"])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--frozen", type=Path)
    parser.add_argument("--native", type=Path)
    args = parser.parse_args()
    if args.self_test and args.frozen is None and args.native is None:
        result = self_test()
    elif not args.self_test and args.frozen and args.native:
        result = from_attempt(args.frozen, args.native)
    else:
        parser.error("--self-test or --frozen DIR --native FILE")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
