"""Проверка точного порядка, маски и двух архивных примеров"""

import math
import unittest
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction as F
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SPEC = spec_from_file_location("offline_r124", HERE / "run.py")
if not SPEC or not SPEC.loader:
    raise ImportError("run")
run = module_from_spec(SPEC)
SPEC.loader.exec_module(run)
api = run.program(HERE.parents[4])
tape = api.tape
FIELD = tape.FIELDS[0]


def sample(ticker, number, observed=True):
    return dict(day=run.FIRST, ticker=ticker, observed=observed,
                values={k: number if k == FIELD else None for k in tape.FIELDS})


def direct(values, x):
    """Независимая проверка по попарным сравнениям без сортировки"""
    if x is None:
        return None
    known = [v for v in values if v is not None]
    return F(sum((x > v) - (x < v) for v in known), 2 * len(known))


class Ranking(unittest.TestCase):
    def test_literal_labels_observed_and_sources(self):
        rows = [sample("ZZ-201312", 1, False), sample("Z", 0), sample("ZA", -3), sample("A", None)]
        before = deepcopy(rows)
        ranked = api.ranks(rows)
        self.assertEqual(rows, before)
        self.assertEqual(list(ranked), ["A", "Z", "ZA", "ZZ-201312"])
        self.assertEqual([x[FIELD] for x in ranked.values()], [None, F(0), F(-1, 3), F(1, 3)])
        self.assertIsInstance(ranked["Z"][FIELD], F)
        for row in ranked.values():
            self.assertEqual(tuple(row), tape.FIELDS)
            self.assertTrue(all(row[f] is None for f in tape.FIELDS[1:]))
        enriched = [dict(r, sources={k: "base" if v is not None else "UNKNOWN"
                                     for k, v in r["values"].items()}) for r in reversed(rows)]
        self.assertEqual(api.ranks(enriched), ranked)

    def test_equal_places_and_neutral(self):
        self.assertIsNone(api.ranks([sample("X", None)])["X"][FIELD])
        self.assertEqual(api.ranks([sample("X", 7)])["X"][FIELD], F(0))
        values = [-2, 0, 0, 2, 4]
        rows = [sample(str(i), x) for i, x in enumerate(values)]
        ranks = api.ranks(rows)
        self.assertEqual([r[FIELD] for r in ranks.values()], [F(-2, 5), F(-1, 10), F(-1, 10), F(1, 5), F(2, 5)])
        self.assertEqual(api.ranks(rows + [sample("k", 0)])["1"][FIELD], F(-1, 12))

    def test_no_rounding(self):
        values = [1, Decimal("1.0"), F(10**30 + 1, 10**30), math.nextafter(1.0, math.inf)]
        ranks = api.ranks([sample(str(i), x) for i, x in enumerate(values)])
        self.assertEqual([r[FIELD] for r in ranks.values()], [F(-1, 4), F(-1, 4), F(1, 8), F(3, 8)])

    def test_all_small_patterns_and_shifts(self):
        for values in product((None, -1, 0, 1), repeat=4):
            rows = [sample(str(i), x) for i, x in enumerate(values)]
            ranks = api.ranks(rows)
            self.assertEqual([r[FIELD] for r in ranks.values()], [direct(values, x) for x in values])
            n = sum(x is not None for x in values)
            for x in (-1, 0, 1):
                new = api.ranks(rows + [sample("added", x)])
                for i, y in enumerate(values):
                    if y is not None:
                        old = ranks[str(i)][FIELD]
                        expected = (F((y > x) - (y < x), 2) - old) / (n + 1)
                        self.assertEqual(new[str(i)][FIELD] - old, expected)

    def test_structural_errors(self):
        a = sample("A", 0)
        b = sample("B", 1)
        for field in ("day", "ticker", "observed", "values"):
            broken = {k: v for k, v in b.items() if k != field}
            with self.assertRaisesRegex(ValueError, field):
                api.ranks([a, broken])
        for bad in ([a, a], [dict(a, day="1996-02-31")], [dict(a, day="19961231")],
                    [a, dict(b, day=run.EARLY)], [dict(a, ticker="")], [dict(a, observed=1)],
                    [dict(a, values={})], [dict(a, values=dict(a["values"], extra=0))]):
            with self.assertRaises(ValueError):
                api.ranks(bad)
        for bad_value in (True, "0", "UNKNOWN", float("nan"), -math.inf, Decimal("Infinity")):
            with self.assertRaisesRegex(ValueError, FIELD):
                api.ranks([sample("A", bad_value)])


class Archive(unittest.TestCase):
    def read(self, day):
        return next(tape.months(tape.dates(day)[-1:]))

    def test_windows_only_authorized_months(self):
        history, signals = [days for _, days in run.windows(tape)]
        self.assertEqual((len(history), len(signals)), (60, 300))
        self.assertEqual((history[0], history[-1]), ("1991-11-29", "1996-10-31"))
        self.assertEqual((signals[0], signals[-1]), ("1996-12-31", "2021-11-30"))
        self.assertNotIn("1996-11-29", history + signals)
        self.assertNotIn("2021-12-31", signals)

    def test_asof_single_block_and_no_disk_in_ranks(self):
        day, base, extra = self.read(run.FIRST)
        with patch.object(Path, "open", side_effect=AssertionError("unexpected file access")):
            ranked = api.ranks(base)
            info, changes = run.disclosure(api, day, base, extra, ranked)
        self.assertEqual(len(ranked), 500)
        self.assertEqual(len(changes), 232)
        self.assertEqual(info["max_tickers"], "JNJ")
        self.assertEqual(info["max_abs_shift"], F(117, 35728))
        self.assertEqual(info["net_shift"], -F(121, 464))
        self.assertEqual(ranked["ADM"]["momentum_21"], F(31, 246))

    def test_each_archived_rank_around_insert(self):
        day, base, extra = self.read(run.FIRST)
        original = deepcopy(base)
        changed, x = run.single_copy(day, base, extra)
        self.assertEqual(x, 0.2595090984582372)
        field = "parkinson_21_annualized"
        before, after = api.ranks(base), api.ranks(changed)
        self.assertEqual(base, original)
        for rows, result in ((base, before), (changed, after)):
            values = [r["values"][field] for r in rows]
            for r in rows:
                self.assertEqual(result[r["ticker"]][field], direct(values, r["values"][field]))
        self.assertIsNone(before["AAMRQ-201312"][field])
        self.assertEqual(after["AAMRQ-201312"][field], F(121, 464))
        self.assertEqual((before["T"][field], after["T"][field]), (F(0), F(-1, 464)))
        self.assertEqual((before["JNJ"][field], after["JNJ"][field]), (F(20, 77), F(119, 464)))
        self.assertEqual(after["MDR"][field] - before["MDR"][field], F(109, 107184))

    def test_apple_only_one_cell(self):
        day, base, extra = self.read(run.EARLY)
        changed, x = run.single_copy(day, base, extra)
        self.assertEqual(x, 0.17511563154382492)
        before, after = api.ranks(base), api.ranks(changed)
        diff = [(k, f, before[k][f], after[k][f]) for k in before for f in tape.FIELDS
                if before[k][f] != after[k][f]]
        self.assertEqual(diff, [("AAPL", "relative_volume_20", None, F(0))])
        self.assertEqual(sum(r["relative_volume_20"] is None for r in after.values()), 499)
        self.assertIsNone(after["AAPL"]["atr_14_pct"])
        self.assertIsNone(after["AAPL"]["parkinson_21_annualized"])

    def test_missing_or_wrong_disclosure(self):
        day, base, extra = self.read(run.FIRST)
        ticker, _ = run.CASES[day]
        single = next(r for r in extra if r["ticker"] == ticker and r["source"] == "early")
        for bad in ([], [dict(single, day=run.EARLY)], [single, single],
                    [single, dict(single, source="verified", id="different")]):
            with self.assertRaises(ValueError):
                run.single_copy(day, base, bad)
        filled, _ = run.single_copy(day, base, extra)
        with self.assertRaises(ValueError):
            run.single_copy(day, filled, extra)

    def test_full_baseline(self):
        results = run.calculate(api)
        spans = run.summary(results)["base_slices"]
        self.assertEqual(len(results["slices"]), 360)
        self.assertEqual(len(results["changes"]), 233)
        self.assertEqual(len(results["fields"]), 22)
        for phase, counts in [("SIGNAL", (150401, 1481500, 172911, 1696)),
                              ("HISTORY", (30000, 229538, 100462, 244))]:
            self.assertEqual(tuple(spans[phase][k] for k in ("members", "known", "missing", "neutral")), counts)
        for row in results["slices"]:
            self.assertEqual(row["known"] + row["missing"], row["members"] * 11)
        for key in (run.FIRST, run.EARLY, run.LAST):
            _, rows, _ = self.read(key)
            self.assertEqual(run.digest(api.ranks(rows)),
                             next(row["rank_sha256"] for row in results["slices"] if row["day"] == key))


if __name__ == "__main__":
    unittest.main()
