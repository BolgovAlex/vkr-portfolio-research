"""Независимая сверка C1. Поименные данные остаются локально."""

import json
from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import ROUND_FLOOR, localcontext
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from itertools import product
from pathlib import Path
from random import Random

PINS = {
    "attempt.json": "b6354878aeaf59ca31bec825d2a25f5bd9362aebd1de59c191530c6edc7a3564",
    "result.json": "f249f3a00d8612706447cd10ca287dbe1388372ab27b2ce2277a1539766edc90",
    "first-decision.json": "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44",
    "common-book.json": "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631",
    "second-decision.json": "158cb9b142292835204b2d9105b8e8c3909f178d2b91a59875b648a4c0367b07",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def original_receipts(frozen):
    verified = {}
    for name, digest in PINS.items():
        raw = (frozen / name).read_bytes()
        require(sha256(raw).hexdigest() == digest, name)
        verified[name] = raw
    return {name: json.loads(raw) for name, raw in verified.items()}


def half_lot_sums(terms):
    choices = (range(0, price * cap + 1, price) for price, cap in terms)
    return Counter(map(sum, product(*choices)))


def group_lot_sums(terms, lower, upper):
    mid = len(terms) // 2
    left = half_lot_sums(terms[:mid])
    right = half_lot_sums(terms[mid:])
    keys = sorted(right)
    totals = Counter()
    for a, count in left.items():
        lo = bisect_left(keys, lower - a)
        hi = bisect_right(keys, upper - a)
        for b in keys[lo:hi]:
            totals[a + b] += count * right[b]
    return totals


def partitions(left, right, low, high, cut):
    counts = [0, 0, 0]
    for (a, left_count), (b, right_count) in product(left.items(), right.items()):
        total = a + b
        if low <= total <= high:
            bucket = 0 if total < cut else 1 if total == cut else 2
            counts[bucket] += left_count * right_count
    return counts


def self_test():
    random = Random(3703)
    total = 0
    for _ in range(600):
        terms = [
            [
                (random.randint(1, 13), random.randrange(4))
                for _ in range(random.randrange(5))
            ]
            for _ in range(2)
        ]
        bands = [sorted(random.choices(range(31), k=2)) for _ in terms]
        low, high = sorted(random.choices(range(61), k=2))
        cut = random.randrange(61)
        counts = [0, 0, 0]
        all_terms = terms[0] + terms[1]
        split = len(terms[0])
        for quantities in product(*(range(cap + 1) for _, cap in all_terms)):
            nominal = [
                q * price for q, (price, _) in zip(quantities, all_terms, strict=True)
            ]
            amounts = (sum(nominal[:split]), sum(nominal[split:]))
            if all(a <= s <= b for s, (a, b) in zip(amounts, bands, strict=True)):
                amount = sum(amounts)
                if low <= amount <= high:
                    counts[int(amount >= cut) + int(amount > cut)] += 1
        histograms = [
            group_lot_sums(group, *band)
            for group, band in zip(terms, bands, strict=True)
        ]
        require(
            partitions(*histograms, low, high, cut) == counts, "синтетический подсчет"
        )
        total += sum(counts)
    # Повторяющиеся суммы и все включенные границы, включая точную отсечку
    histogram = group_lot_sums([(1, 1), (1, 1)], 0, 2)
    require(histogram == {0: 1, 1: 2, 2: 1}, "кратность одинаковых сумм")
    require(partitions(histogram, histogram, 1, 3, 2) == [4, 6, 4], "границы")
    return {"synthetic_cases": 601, "synthetic_vectors_in_600": total}


def reconstruction(frozen):
    from unittest.mock import patch

    import pandas as pd
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
        run,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import (
        _whole_lots,
    )
    from threadpoolctl import threadpool_limits

    saved = original_receipts(frozen)
    attempt = saved["attempt.json"]
    results = saved["result.json"]
    book = saved["common-book.json"]
    second = saved["second-decision.json"]
    require(attempt["id"] == "7fbcc770201440928cfe00177004f913", "A3 attempt")
    require(
        attempt["code"]["commit"] == "5b81cbbc4220a63685f2fdf659204b7782dbafa3",
        "код A2",
    )
    for name, digest in attempt["code"]["sha256"].items():
        require(
            sha256(Path(run.__file__).with_name(name).read_bytes()).hexdigest()
            == digest,
            name,
        )
    require(results["status"] == "blocked_selection", "статус A3")
    require(second["selection"]["reason"] == "node_limit", "причина остановки")
    run.check_inputs()
    with localcontext() as decimal, threadpool_limits(limits=1):
        decimal.prec = 40
        with run.archive_feed(boundaries=(run.FIRST, run.SECOND)) as source:
            for day, name in (
                (run.FIRST, "first-decision.json"),
                (run.SECOND, "second-decision.json"),
            ):
                archive = source(day)
                point = book["checkpoints"][str(day)]
                signal = saved[name]["signal"]
                require(
                    set(archive.windows)
                    == {d for d in (run.FIRST, run.SECOND) if d <= day},
                    "окна",
                )
                require(
                    max(archive.tape[0].index.get_level_values("date"))
                    == pd.Timestamp(day),
                    "отсечка закрытий",
                )
                require(
                    set(archive.tape[2]) == set(archive.windows), "отсечка сигналов"
                )
                require(all(d <= day for d in archive.tape[3]), "отсечка сессий")
                held = {key: D(value) for key, value in point["positions"].items()}
                nav, cash = D(point["nav_usd"]), D(point["settled_cash_usd"])
                window = archive.windows[day]
                context = run.p19.ANNUAL.year.retry_certified_design(
                    window, archive.rule, archive.config, archive.design_seeds[day], []
                )
                require(tuple(window[0]) == tuple(context[0]), "состав окна")
                frame = archive.tape[2][day].set_index(
                    "security_id", verify_integrity=True
                )
                price_candidates = frame.close_nominal_candidate_usd.to_dict()
                closing = archive.tape[0].loc[pd.Timestamp(day), run.MARK]
                price_candidates.update({key: closing[key] for key in held})
                prices = {
                    key: D(str(price_candidates[key]))
                    for key in set(window[0]) | held.keys()
                }
                band = D(archive.settings["limit_band"])
                seed = archive.risk_seeds[day]
                require(
                    prices
                    == {key: D(value) for key, value in signal["prices"].items()},
                    "цены " + str(day),
                )
                require(
                    held == {key: D(value) for key, value in signal["held"].items()},
                    "позиции " + str(day),
                )
                require(
                    (nav, cash, band, str(day), seed)
                    == (
                        D(signal["nav"]),
                        D(signal["cash"]),
                        D(signal["band"]),
                        signal["day"],
                        signal["seed"],
                    ),
                    "состояние сигнала " + str(day),
                )
                scenarios = run.p19.verify_draws(
                    archive.design_seeds[day], seed, context, archive.config
                )
                require(
                    scenarios == results["scenarios"][str(day)], "сценарии " + str(day)
                )
            require(scenarios == second["scenarios"], "сценарии 30.07")
            profile, config, grid = archive.profile, archive.config, archive.grid
            with (
                archive.rights.adapt(),
                patch.object(
                    run.GATE,
                    "independent_assess",
                    run.p19.cash_prefix.DEVELOPMENT.active_independent_assess,
                ),
            ):
                native = run.p19.ANNUAL.bounded_orders(
                    profile, config, {seed: day}, D(".20"), grid
                )
                _, orders, audit = native(
                    context,
                    profile,
                    config,
                    "equal",
                    held,
                    dict(sorted(prices.items())),
                    nav,
                    cash,
                    D(".0003"),
                    band,
                    grid,
                    seed,
                )
            require(audit["status"] == run.PASSED, "заявки native P19")
        rows = sorted(
            (key, quantity, limit) for key, quantity, limit in orders if quantity > 0
        )
        ids, lots, limits = zip(*rows, strict=True)
        require(len(set(ids)) == len(ids), "повторное имя native")
        require(all(q == int(q) for q in lots), "целые покупки native")
        require(set(ids) <= set(context[0]), "покупки внутри окна")
        marks = [prices[key] for key in ids]
        target = (
            sum(m * q for m, q in zip(marks, lots, strict=True)) * D(".75")
        ).quantize(D(".01"), rounding=ROUND_FLOOR)
        rounded, _ = _whole_lots(
            [Fraction(q) * Fraction(3, 4) for q in lots],
            list(map(Fraction, marks)),
            Fraction(target),
            ids,
        )
    sales = [(k, q, limit) for k, q, limit in orders if q < 0]
    control = tuple(
        sales
        + [
            (k, D(q), limit)
            for k, q, limit in zip(ids, rounded, limits, strict=True)
            if q
        ]
    )
    require(
        control
        == tuple((k, D(q), D(limit)) for k, q, limit in second["reference"]["orders"]),
        "контроль S",
    )
    cents = [int(m * 100) for m in marks]
    require(
        all(D(c) / 100 == p for c, p in zip(cents, marks, strict=True)),
        "цены в целых центах",
    )
    law_rows = len(context[2])
    require(
        law_rows * len(ids)
        == second["selection"]["limit_boundary"]["start_instrument_pairs"]
        == 6264,
        "строки закона x покупки",
    )
    items = sorted(
        zip(ids, map(int, lots), cents, rounded, strict=True),
        key=lambda x: (x[1] * x[2], x[0]),
    )
    largest_s = max(c * q for _, _, c, q in items)
    mid = len(items) // 2
    groups = (items[:mid], items[mid:])
    budgets = [sum(c * q for _, _, c, q in group) for group in groups]
    nominal = sum(budgets)
    slack = nominal // 50
    receipt = second["selection"]
    require(budgets == receipt["group_budget_cents"] == [29062, 46073], "бюджеты групп")
    require(
        (nominal, slack)
        == (receipt["target_cents"], receipt["allowance_cents"])
        == (75135, 1502),
        "коридор",
    )
    low, high, cut = nominal - slack, nominal, 73668
    terms = [[(c, min(q, largest_s // c)) for _, q, c, _ in group] for group in groups]
    geometry_rows = sorted(
        (key, price, group_number, ceiling, s_lots)
        for group_number, (group, limits) in enumerate(zip(groups, terms, strict=True))
        for (key, _, price, s_lots), (_, ceiling) in zip(group, limits, strict=True)
    )
    geometry_body = (
        json.dumps(geometry_rows, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode()
    support_shifts = sum(
        1 + min(cap, nominal // price) for group in terms for price, cap in group
    )
    require(support_shifts == receipt["support_shifts"] == 61, "поддержка лотов")
    hists = [
        group_lot_sums(g, b - slack, b + slack)
        for g, b in zip(terms, budgets, strict=True)
    ]
    counts = partitions(*hists, low, high, cut)
    require(
        counts[0] <= receipt["enumerated_vectors"] <= sum(counts[:2])
        and receipt["enumerated_vectors"] == 18219,
        "остановка на 73668",
    )
    stats = {
        "native_buy_names": len(rows),
        "zero_in_S": sum(q == 0 for q in rounded),
        "law_rows": law_rows,
        "law_times_names": law_rows * len(ids),
        "groups_caps_sha256": sha256(geometry_body).hexdigest(),
        "group_sizes": [len(group) for group in groups],
        "group_budgets_cents": budgets,
        "group_intervals_cents": [[b - slack, b + slack] for b in budgets],
        "largest_S_name_cents": largest_s,
        "cap_sum": [sum(q for _, q in group) for group in terms],
        "cap_max": [max(q for _, q in group) for group in terms],
        "support_shifts": support_shifts,
        "group_sums": [len(h) for h in hists],
        "group_vectors": [sum(h.values()) for h in hists],
        "total_interval_cents": [low, high],
        "cut_cents": cut,
        "N": sum(counts),
        "below_at_above": counts,
    }
    return [[key, int(q)] for key, q in zip(ids, lots, strict=True)], stats


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--frozen", type=Path)
    parser.add_argument("--native-out", type=Path)
    parser.add_argument("--expected-native", type=Path)
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
    else:
        native, stats = reconstruction(args.frozen)
        body = (
            json.dumps(native, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode()
        with args.native_out.open("xb") as stream:
            stream.write(body)
        stats["native_sha256"] = sha256(body).hexdigest()
        if args.expected_native:
            baseline = args.expected_native.read_bytes()
            supplied = json.loads(baseline)
            require(
                isinstance(supplied, list)
                and all(
                    isinstance(row, list)
                    and len(row) == 2
                    and isinstance(row[0], str)
                    and type(row[1]) is int
                    and row[1] > 0
                    for row in supplied
                ),
                "формат native исполнителя",
            )
            for i, (actual, expected) in enumerate(zip(supplied, native), 1):
                require(
                    actual == expected,
                    f"первое расхождение native, строка {i}, ключ {expected[0]}",
                )
            require(len(supplied) == len(native), "расхождение числа строк native")
            stats["expected_native_sha256"] = sha256(baseline).hexdigest()
            stats["native_bytes_match"] = baseline == body
        print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
