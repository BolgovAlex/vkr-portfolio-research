"""Проверки J2 на синтетических заявках и сравнение с A2."""

import json
import unittest
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
from itertools import product
from math import nextafter
from random import Random

import numpy as np

from .. import selection as a2
from .selection import CANONICAL_VERSION, PARTIAL_VERSION, select
from .traversal import SearchLimits


def model(values):
    size = len(values)
    return a2.Forecast((1.0,) * size, tuple(values), (0.0,) * size)


def direct(buys, cash, diagonal):
    reference = tuple(buy.reference_lots for buy in buys)
    marks = tuple(buy.mark_cents for buy in buys)
    indices = [tuple(i for i, buy in enumerate(buys) if buy.group == g) for g in (0, 1)]
    budgets = [sum(reference[i] * marks[i] for i in group) for group in indices]
    target = sum(budgets)
    slack = target // 50
    if not target:
        return []
    factor = Fraction(10003, 10000)
    units = tuple(Fraction(buy.limit) * factor for buy in buys)
    reference_ok = (
        sum(q * unit for q, unit in zip(reference, units, strict=True)) <= cash
    )
    choices, controls = [], {}
    for lots in product(*(range(buy.cap + 1) for buy in buys)):
        sides = [sum(lots[i] * marks[i] for i in group) for group in indices]
        total = sum(sides)
        if not target - slack <= total <= target or any(
            abs(value - budget) > slack
            for value, budget in zip(sides, budgets, strict=True)
        ):
            continue
        reserve = sum(q * unit for q, unit in zip(lots, units, strict=True))
        choices.append((total, reserve, lots))
        if reserve <= cash and reference_ok:
            distance = sum(
                abs(q - s) * p for q, s, p in zip(lots, reference, marks, strict=True)
            )
            rank = (distance, lots)
            controls[total, reserve] = min(rank, controls.get((total, reserve), rank))
    order = indices[0] + indices[1]
    result = []
    for total, reserve, lots in sorted(
        choices, key=lambda row: tuple(row[2][i] for i in order)
    ):
        funded = reserve <= cash
        control = None
        if not funded:
            stage = "cash_rejected"
        elif not reference_ok:
            stage = "reference_unfunded"
        else:
            control = controls[total, reserve][1]
            if lots == control:
                stage = "matched_control"
            else:
                gain = Fraction(
                    sum(
                        (m * m - q * q) * p * p * d
                        for q, m, p, d in zip(
                            lots, control, marks, diagonal, strict=True
                        )
                    ),
                    total * total,
                )
                stage = (
                    "variance_pass"
                    if gain > Fraction(1, 10**15)
                    else "variance_rejected"
                )
        result.append((total, reserve, lots, funded, control, stage))
    return result


def read_journal(journal):
    lines = journal.getvalue().splitlines()
    header = json.loads(lines[0])
    rows = []
    for line in lines[1:]:
        total, reserve, lots, funded, control, stage = json.loads(line)
        rows.append(
            (
                total,
                Fraction(reserve),
                tuple(lots),
                funded,
                tuple(control) if control is not None else None,
                stage,
            )
        )
    return header, rows


def four_buys():
    return tuple(
        a2.Buy(f"i{i}", 100, D("1.01"), i // 2, 1, int(i % 2 == 0)) for i in range(4)
    )


class J2Tests(unittest.TestCase):
    def test_random_sets_controls_filters_and_decisions(self):
        random = Random(47005)
        counts = {
            "vectors": 0,
            "cash_rejected": 0,
            "variance_eligible": 0,
            "nominal_rejected": 0,
        }
        for case in range(500):
            size = random.randint(2, 6)
            buys = []
            for i in range(size):
                cap = random.randint(0, 3)
                buys.append(
                    a2.Buy(
                        f"n{i}",
                        random.choice((99, 100, 100, 101, 105)),
                        D(random.choice(("1.01", "1.01", "1.02", "1.010001"))),
                        (i % 2 if case % 5 else random.randrange(2)),
                        cap,
                        random.randint(0, cap),
                    )
                )
            diagonal = tuple(random.randrange(5) for _ in buys)
            covariance = np.diag(diagonal)
            coefficients = (-0.25, 0.0, 0.125, 0.25, 0.5)
            gated = model([random.choice(coefficients) for _ in buys])
            forced = model([random.choice(coefficients) for _ in buys])
            with localcontext() as context:
                context.prec = 40
                reference = tuple(buy.reference_lots for buy in buys)
                needed = a2.reserve(reference, buys)
                cash = random.choice(
                    (D(0), needed, max(D(0), needed - D("0.000001")), D(100))
                )
                with self.subTest(case=case, buys=buys, cash=cash):
                    journal = BytesIO()
                    packages, receipt = select(
                        buys, cash, covariance, gated, forced, journal=journal
                    )
                    expected, old = a2.select(buys, cash, covariance, gated, forced)
                    self.assertEqual(packages, expected)
                    for key in (
                        "status",
                        "reason",
                        "complete",
                        "target_cents",
                        "allowance_cents",
                        "group_budget_cents",
                        "enumerated_vectors",
                        "cash_rejected",
                        "paired_buckets",
                        "variance_eligible",
                        "winners",
                        "positive_candidates",
                        "packages",
                    ):
                        if key in old:
                            self.assertEqual(receipt[key], old[key], key)
                    header, rows = read_journal(journal)
                    self.assertEqual(
                        header, [CANONICAL_VERSION, [buy.security_id for buy in buys]]
                    )
                    self.assertEqual(rows, direct(buys, Fraction(cash), diagonal))
                    self.assertEqual(
                        receipt["canonical_sha256"],
                        sha256(journal.getvalue()).hexdigest(),
                    )
                    counts["vectors"] += len(rows)
                    counts["cash_rejected"] += receipt["cash_rejected"]
                    counts["variance_eligible"] += receipt["variance_eligible"]
                    counts["nominal_rejected"] += receipt["nominal_rejected"]
        self.assertTrue(all(counts.values()), counts)
        print(json.dumps({"direct_a2_cases": 500, **counts}, sort_keys=True))

    def test_quotas_inclusive_and_partial_journal(self):
        buys = tuple(a2.Buy(str(i), 1, D("0.01"), i, 26, 25) for i in (0, 1))
        empty = model([0.0, 0.0])
        base = (buys, D(0), np.eye(2), empty, empty)
        _, ok = select(*base, limits=SearchLimits(work=119, vectors=5))
        self.assertEqual(
            (ok["work"], ok["enumerated_vectors"], ok["cash_rejected"]), (119, 5, 5)
        )
        self.assertTrue(ok["complete"])
        for limits, reason in (
            (SearchLimits(work=118, vectors=5), "j2_work_limit"),
            (SearchLimits(work=119, vectors=4), "j2_vector_limit"),
        ):
            with self.subTest(reason=reason):
                journal = BytesIO()
                packages, receipt = select(*base, limits=limits, journal=journal)
                self.assertEqual(receipt["reason"], reason)
                self.assertFalse(receipt["complete"])
                self.assertIsNone(receipt["canonical_sha256"])
                self.assertEqual(set(packages.values()), {(25, 25)})
                header, rows = read_journal(journal)
                self.assertEqual(header[0], PARTIAL_VERSION)
                self.assertEqual(len(rows), receipt["partial_rows"])
                self.assertEqual(receipt["partial_rows"], receipt["enumerated_vectors"])
                self.assertTrue(
                    all(row[-2:] == (None, "cash_rejected") for row in rows)
                )

    def test_money_and_variance_thresholds(self):
        buys = four_buys()
        money = a2.MIN_GAIN
        for e, wins in (
            (nextafter(money, 0.0), False),
            (money, False),
            (nextafter(money, 1.0), True),
        ):
            with self.subTest(e=e):
                gains = model([0.0, e, 0.0, e])
                args = (buys, D("2.020606"), np.diag([1, 0, 1, 0]), gains, gains)
                packages, receipt = select(*args)
                self.assertEqual(receipt["winners"], {"J": wins, "F": wins})
                self.assertEqual(packages, a2.select(*args)[0])
                self.assertEqual(receipt["exact_selection_status"], "UNKNOWN")
        gains = model([0.0, 0.25, 0.0, 0.25])
        v = float(4 * a2.p27.MIN_VARIANCE_IMPROVEMENT)
        for diag, eligible in ((nextafter(v, 0.0), 0), (v, 0), (nextafter(v, 1.0), 2)):
            with self.subTest(diag=diag):
                args = (buys, D("2.020606"), np.diag([diag, 0, 0, 0]), gains, gains)
                self.assertEqual(select(*args)[1]["variance_eligible"], eligible)
                self.assertEqual(a2.select(*args)[1]["variance_eligible"], eligible)

    def test_cash_boundary_and_unfunded_reference(self):
        buys = four_buys()
        gains = model([0, 1, 0, 1])
        for cash, rejected in (
            (D("2.020606"), 0),
            (D("2.0206059999999999999999999999999999999999999"), 4),
        ):
            with self.subTest(cash=cash):
                _, receipt = select(buys, cash, np.eye(4), gains, gains)
                self.assertEqual(receipt["cash_rejected"], rejected)
        buys = (a2.Buy("i0", 100, D("1.02"), 0, 1, 1), *buys[1:])
        journal = BytesIO()
        _, receipt = select(
            buys, D("2.020606"), np.eye(4), gains, gains, journal=journal
        )
        self.assertEqual(receipt["status"], "reference_unfunded")
        self.assertEqual(
            (receipt["cash_rejected"], receipt["reference_unfunded"]), (2, 2)
        )
        self.assertTrue(all(row[-2] is None for row in read_journal(journal)[1]))

    def test_nonrepresentable_reserve_stops_before_grouping(self):
        buys = (a2.Buy("x", 100, D("1." + ("2" * 42)), 0, 1, 1),)
        gains = model([1.0])
        _, receipt = select(buys, D(2), np.eye(1), gains, gains)
        self.assertEqual(receipt["reason"], "j2_reserve_precision")
        self.assertFalse(receipt["complete"])
        self.assertIsNone(receipt["canonical_sha256"])


if __name__ == "__main__":
    unittest.main()
