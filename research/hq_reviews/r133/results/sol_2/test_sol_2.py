"""Авторские пробы с вымышленным счетом и отсутствующим файлом исхода"""

import json
import sys
import unittest
from contextlib import contextmanager
from copy import deepcopy
from math import fsum
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131.results.sol_2.api import advance, align
from r133 import feed
from r133.results.sol_2.analytics import Month, annually, collect
from r133.results.sol_2.api import history, walk
from r133.results.sol_2.history import date
from r133.results.sol_2.replay import RATE, START_NAV, WalkStop
from r133.results.sol_2.run import SIGNALS, write_csv


GRID = (
    ("2020-11-30", "2020-12-31"),
    ("2020-12-31", "2021-01-29"),
    ("2021-01-29", "2021-02-26"),
    ("2021-02-26", "2021-03-31"),
)
DAYS = tuple(day for day, _ in GRID)
CLOSES = tuple(end for _, end in GRID)
KEYS = (("TEST_OLD", "TEST_SAME", "TEST_GONE"), ("TEST_NEW", "TEST_SAME", "TEST_SMALL"), (), ("TEST_BACK",))
RETURNS = ((0.04, 0.02, 0.01), (0.03, None, None), (), (0.01,))
BOOKS = feed.BOOKS


def fixture():
    states = {b: dict(nav=START_NAV, positions={}, prior="STRICT") for b in BOOKS}
    records, outcomes = [], []
    for i, (day, end) in enumerate(GRID):
        keys = KEYS[i]
        links = {"TEST_NEW": "TEST_OLD"} if i == 1 else {}
        job = dict(day=day, end=end, keys=keys, links=links, ready=bool(keys))
        order = {}
        for book in BOOKS:
            state = states[book]
            c, e = align(job, state["positions"])
            targets = ((0.07, 0.06, 0.04),
                       (0.06, 0.0, {"H": 1e-18, "B": 0.03, "E": 0.0, "M": 0.0}[book]),
                       (), (0.05,))[i]
            turnover = e + fsum(abs(x - y) for x, y in zip(targets, c, strict=True))
            order[book] = dict(x=targets, nav=state["nav"], exit=e, turnover=turnover,
                               fee=RATE * turnover, prior=state["prior"])
            closed = advance(job, state["nav"], state["positions"], targets, RETURNS[i])
            status = "FLAT" if state["prior"] == "FLAT" or closed["missing_weight"] > 0 else "STRICT"
            states[book] = dict(nav=closed["nav"], positions=closed["positions"], prior=status)
        records.append((job, order, None))
        outcomes.append(dict(start=day, day=end, rows={
            key: {"values": {"snapshot": result}} for key, result in zip(keys, RETURNS[i], strict=True)
        }))
    return records, outcomes


@contextmanager
def source(*, records=None, outcomes=None, calls=None, disk=False):
    default_records, default_outcomes = fixture()
    if records is None:
        records = default_records
    if outcomes is None:
        outcomes = default_outcomes

    def jobs(root, *, through):
        if calls is not None:
            calls.append(("records", through))
        return (row for row in records if row[0]["day"] <= through)

    def prior(root, *, through):
        if calls is not None:
            calls.append(("outcomes", through))
        # В испытании с диском последний пакет отсутствует физически
        for expected, body in zip(CLOSES, outcomes, strict=True):
            if expected > through:
                break
            if disk:
                with (root / f"{expected}.json").open() as stream:
                    yield json.load(stream)
            else:
                yield body

    with patch.multiple(feed, DAYS=DAYS, CALENDAR=(DAYS[0], *CLOSES), FIRST=DAYS[0], LAST=DAYS[-1], END=CLOSES[-1],
                        records=jobs, outcomes=prior):
        yield


class AccessTests(unittest.TestCase):
    def test_before_signal_physically_works_without_its_outcome_file(self):
        _, outcomes = fixture()
        calls = []
        with TemporaryDirectory() as tmp, source(calls=calls, disk=True):
            root = Path(tmp)
            (root / f"{CLOSES[0]}.json").write_text(json.dumps(outcomes[0]))
            before = list(walk(root, DAYS[1], False))
            self.assertEqual(len(before), 2)
            self.assertIsNone(before[-1][4])
            self.assertEqual(calls, [("records", DAYS[1]), ("outcomes", DAYS[1])])
            with self.assertRaises(WalkStop) as error:
                list(walk(root, DAYS[1], True))
            self.assertEqual(error.exception.day, DAYS[1])
            self.assertEqual(error.exception.stage, "OUTCOME")
            self.assertEqual(calls[-1], ("outcomes", CLOSES[1]))

    def test_first_signal_does_not_create_outcome_stream(self):
        with source(), patch.object(feed, "outcomes", side_effect=AssertionError("Исход рано запрошен")):
            row = next(walk(Path("unused"), DAYS[0], False))
        self.assertIsNone(row[4])
        self.assertTrue(all(b["nav"] == 100000 for b in row[3].values()))

    def test_before_is_unchanged_when_current_outcome_changes(self):
        _, values = fixture()
        copy = deepcopy(values)
        copy[1]["rows"]["TEST_NEW"]["values"]["snapshot"] = 0.4
        with source(outcomes=values):
            first = list(walk(Path("unused"), DAYS[1], True))[-1]
        with source(outcomes=copy):
            second = list(walk(Path("unused"), DAYS[1], True))[-1]
            without = list(walk(Path("unused"), DAYS[1], False))[-1]
        self.assertEqual(first[:4], second[:4])
        self.assertEqual(first[:4], without[:4])
        self.assertNotEqual(first[4]["H"]["nav"], second[4]["H"]["nav"])

    def test_incompatible_order_stops_before_opening_outcomes(self):
        jobs, _ = fixture()
        jobs[0][1]["M"]["nav"] = 1.0
        with source(records=jobs), patch.object(feed, "outcomes", side_effect=AssertionError("Преждевременный исход")):
            with self.assertRaises(WalkStop) as error:
                next(walk(Path("unused"), DAYS[1], True))
        self.assertEqual(error.exception.public(), {
            "day": DAYS[0], "end": CLOSES[0], "stage": "PLAN", "reason": "INPUT_NAV", "book": "M", "status": "STOP",
        })

    def test_unknown_signal_and_non_boolean_after(self):
        with source(), self.assertRaises(ValueError):
            next(walk(Path("unused"), CLOSES[-1], True))
        with source(), self.assertRaises(ValueError):
            next(walk(Path("unused"), DAYS[0], 1))

    def test_wrong_outcome_date_preserves_closed_prefix(self):
        _, outcomes = fixture()
        outcomes[1]["day"] = "2021-01-28"
        with source(outcomes=outcomes):
            summary, _, _ = collect(walk(Path("unused"), DAYS[-1], True))
        self.assertEqual(summary["status"], "STOP")
        self.assertEqual(summary["strict"]["end"], CLOSES[0])
        self.assertEqual(summary["audit"]["reproduced_signals"], 1)
        self.assertEqual(summary["stop"]["reason"], "OUTCOME_CALENDAR")


class BookTests(unittest.TestCase):
    def test_year_end_carries_holdings_and_cash_then_charges_exit(self):
        with source():
            close, next_close, cash_month, returned = walk(Path("unused"), DAYS[-1], True)
        old, before = close[4]["H"], next_close[3]["H"]
        self.assertEqual(before["nav"], old["nav"])
        self.assertEqual(before["positions"], old["positions"])
        aligned, e = align(next_close[0], before["positions"])
        self.assertEqual(aligned, (old["positions"]["TEST_OLD"], 0, 0))
        self.assertAlmostEqual(e, old["positions"]["TEST_GONE"] + old["positions"]["TEST_SAME"])
        plan = next_close[1]["H"]
        self.assertAlmostEqual(plan["exit"], e)
        prev = next_close[4]["H"]
        self.assertAlmostEqual(cash_month[4]["H"]["cash"],
                               prev["nav"] - prev["nav"] * RATE * fsum(prev["positions"].values()))
        self.assertEqual(cash_month[4]["H"]["cash"], returned[3]["H"]["nav"])
        self.assertEqual(cash_month[4]["H"]["positions"], {})

    def test_strict_before_first_missing_then_flat_and_zero_positions(self):
        with source():
            rows = list(walk(Path("unused"), DAYS[-1], True))
        first = rows[1]
        self.assertEqual(first[3]["H"]["prior"], "STRICT")
        self.assertEqual(first[4]["H"]["status"], "FLAT")
        self.assertEqual(first[4]["H"]["missing_weight"], 1e-18)
        self.assertEqual(first[4]["B"]["missing_weight"], 0.03)
        self.assertEqual(first[4]["M"]["missing_weight"], 0)
        self.assertEqual(first[4]["M"]["status"], "STRICT")
        self.assertEqual(rows[-1][4]["H"]["status"], "FLAT")
        self.assertEqual(rows[-1][4]["H"]["missing_weight"], 0)

    def test_consumer_cannot_mutate_internal_or_other_emitted_states(self):
        with source():
            rows = walk(Path("unused"), DAYS[-1], True)
            first = next(rows)
            saved = deepcopy(first[4]["H"])
            first[4]["H"]["positions"]["TEST_OLD"] = 1
            first[3]["H"]["positions"]["TEST_FAKE"] = 1
            second = next(rows)
            self.assertEqual(second[3]["H"]["positions"], saved["positions"])
            self.assertEqual(second[3]["H"]["nav"], saved["nav"])
            self.assertNotIn("TEST_FAKE", second[3]["M"]["positions"])
            next(rows)
            self.assertEqual(second[3]["H"]["positions"], saved["positions"])

    def test_open_history_serializes_without_positions_and_has_one_handoff(self):
        with source():
            r = history(Path("unused"))
        self.assertEqual(r["audit"]["year_handoffs"], 1)
        self.assertEqual(r["audit"]["book_year_handoffs"], 4)
        self.assertEqual(r["strict"]["months"], 1)
        self.assertEqual(r["flat"]["months"], 4)
        self.assertEqual(r["first_missing"]["H"]["end"], CLOSES[1])
        self.assertIsNone(r["first_missing"]["M"])
        self.assertNotIn("TEST_", json.dumps(r, allow_nan=False))
        self.assertLess(r["audit"]["max_money_error_usd"], 1e-8)

    def test_local_date_separates_public_counts_and_private_fields(self):
        with source():
            open_result = date(Path("unused"), DAYS[1])
            private_result = date(Path("unused"), DAYS[1], after=True, private=True)
        public = json.dumps(open_result, allow_nan=False)
        self.assertNotIn("TEST_", public)
        self.assertIsNone(open_result["private"])
        self.assertEqual(open_result["public"]["books"]["H"]["status"], "OUTCOME_UNOPENED")
        self.assertEqual(private_result["public"]["books"]["H"]["status"], "FLAT")
        self.assertIn("TEST_NEW", private_result["private"]["H"]["targets"])

    def test_signals_schema_is_day_then_fixed_book_order(self):
        with source():
            _, signals, _ = collect(walk(Path("unused"), DAYS[-1], True))
        for index, row in enumerate(signals):
            self.assertEqual(tuple(row), SIGNALS)
            self.assertEqual((row["day"], row["book"]), (DAYS[index // 4], BOOKS[index % 4]))
        self.assertEqual(signals[4]["positive"], 2)
        self.assertEqual(signals[6]["positive"], 1)
        self.assertEqual((signals[8]["ready"], signals[8]["eligible"], signals[8]["prior"]), (0, 0, "FLAT"))
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "signals.csv"
            write_csv(out, signals, SIGNALS)
            self.assertEqual(out.read_bytes().split(b"\n")[0], b"day,book,ready,eligible,positive,prior")
            self.assertNotIn(b"\r", out.read_bytes())

    def test_annual_drawdown_has_peak_and_trough_inside_year_with_december_start(self):
        ends = tuple(f"2020-{month:02d}-28" for month in range(1, 13))
        values = [105, 110, 82.5] + [120] * 9
        dates = ("2019-12-31",) + ends
        rows = [Month(dates[i], end, True, True, "STRICT", False, 100 if i == 0 else values[i-1],
                      values[i], 20, 1, 0.1, 10, 0, 0, 0, 0) for i, end in enumerate(ends)]
        with patch.object(feed, "CALENDAR", dates):
            result = list(annually(dict.fromkeys(BOOKS, rows)))[0]
        self.assertEqual(result["start"], "2019-12-31")
        self.assertEqual((result["drawdown_peak"], result["drawdown_trough"]), (ends[1], ends[2]))
        self.assertAlmostEqual(result["max_drawdown"], 0.25)
        self.assertAlmostEqual(result["annual_return"], 0.2)
        self.assertEqual(result["cumulative_fees_usd"], 12)


if __name__ == "__main__":
    unittest.main()
