import csv
import io
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import product
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from archive import ArchiveIssue, read_batches, rows
from run import BATCHES, PERIODS, build, load_bytes, measure
from turnover import (
    ISOLATION_WIDTH, LINKS, THRESHOLD, Batch, at_bound, contact, envelope,
    group_for, polynomial, witness,
)


ROOT = ROLE.parents[4]


def term(model, day, value, fixed=False) -> tuple[Batch, int]:
    sign = 1 if model == "B" else -1
    return Batch("2020", model, "2020-01-01", day, F(value), F(100), fixed), sign


def make_box(c, p, q):
    fixed_model = "B" if c >= 0 else "M"
    terms = [term(fixed_model, "2020-01-02", abs(c), True),
             term("B", "2020-02-03", p), term("M", "2020-02-04", q)]
    return terms, envelope(terms, "independent")


class BoundTests(unittest.TestCase):
    def test_group_extrema_match_all_small_corners_with_zero_nominal(self):
        terms = [
            term("B", "2020-01-02", 80, True), term("M", "2020-01-02", 70, True),
            term("B", "2020-02-03", 20), term("M", "2020-02-03", 15),
            term("B", "2020-03-02", 0), term("M", "2020-03-02", 8),
        ]
        e = F(1, 3)
        expected = {"independent": (20, 23), "common": (0, 3), "by_date": (5, 8)}
        for link in LINKS:
            with self.subTest(link=link):
                box = envelope(terms, link)
                self.assertEqual((box.fixed_pp, box.positive_pp, box.negative_pp), (10, *expected[link]))
                extrema = []
                for signs in product((-e, e), repeat=len(box.groups)):
                    error = {None: F(), **dict(zip(box.groups, signs, strict=True))}
                    extrema.append(sum(sign * batch.turnover_pct / (1 + error[group_for(batch, link)])
                                       for batch, sign in terms))
                self.assertEqual(box.bounds(e), (min(extrema), max(extrema)))
                for side, exact in zip(("lower", "upper"), box.bounds(e), strict=True):
                    proof = witness(terms, link, box, e, side)
                    self.assertEqual(sum(row["signed_witness_pp"] for row in proof), exact)
                    self.assertTrue(all(row["relative_error"] == 0 for row in proof if row["fixed"]))
                    self.assertTrue(all(row["signed_witness_pp"] == 0 for row in proof if row["gross_usd"] == 0))

    def test_zero_groups_and_constant_at_threshold(self):
        terms, box = make_box(25, 0, 0)
        self.assertEqual(box.bounds(F(3, 4)), (25, 25))
        for side in ("lower", "upper"):
            self.assertEqual(box.limit(side), 25)
            self.assertTrue(all(row["relative_error"] == 0 for row in witness(terms, "independent", box, F(3, 4), side)))
        answer = contact(box)
        self.assertEqual((answer.lower, answer.upper, answer.strict_possible), (0, 0, False))

    def test_zero_net_group_preserves_common_turnover_difference(self):
        terms = [term("B", "2020-02-03", 20), term("M", "2020-02-03", 20)]
        for link in ("common", "by_date"):
            box = envelope(terms, link)
            self.assertEqual(list(box.groups.values()), [0])
            self.assertEqual(box.bounds(F(9, 10)), (0, 0))
            self.assertIsNone(contact(box).lower)
        lo, hi = envelope(terms, "independent").bounds(F(1, 2))
        self.assertLess(lo, 0)
        self.assertGreater(hi, 25)

    def test_one_sided_exact_limits_at_excluded_e_one(self):
        for c, p, q, side in ((0, 50, 0, "lower"), (30, 0, 10, "upper")):
            with self.subTest(side=side):
                _, box = make_box(c, p, q)
                answer = contact(box)
                self.assertEqual(answer.side, side)
                self.assertEqual(box.limit(side), THRESHOLD)
                self.assertIsNone(answer.lower)
                self.assertFalse(answer.strict_possible)
                boundary = at_bound(box, F(999, 1000), side)
                direction = 1 if side == "lower" else -1
                self.assertGreater(direction * (boundary - 25), 0)
                with self.assertRaises(ValueError):
                    box.bounds(F(1))

    def test_exact_rational_contacts_linear_and_one_sided_cases(self):
        for c, p, q, exact, side in (
            (0, 30, 0, F(1, 5), "lower"),
            (30, 0, 8, F(3, 5), "upper"),
            (25, 6, 1, F(5, 7), "lower"),
        ):
            _, box = make_box(c, p, q)
            answer = contact(box)
            self.assertEqual((answer.lower, answer.upper, answer.side), (exact, exact, side))
            self.assertEqual(at_bound(box, exact, side), 25)
            self.assertEqual(polynomial(answer.poly, exact), 0)
            e = (exact + 1) / 2
            reached = at_bound(box, e, side)
            direction = -1 if side == "lower" else 1
            self.assertGreater(direction * (reached - 25), 0)

    def test_baseline_equality_and_nonconstant_groups(self):
        _, box = make_box(20, 6, 1)
        answer = contact(box)
        self.assertEqual((answer.lower, answer.upper, answer.side, answer.strict_possible), (0, 0, "upper", True))
        self.assertGreater(at_bound(box, F(1, 10_000), "upper"), 25)

    def test_irrational_roots_on_both_boundaries_are_isolated_exactly(self):
        for c, p, q, side in ((5, 30, 5, "lower"), (0, 8, 7, "upper")):
            _, box = make_box(c, p, q)
            answer = contact(box)
            lo, hi = answer.lower, answer.upper
            assert lo is not None and hi is not None
            self.assertEqual(answer.side, side)
            self.assertLess(lo, hi)
            self.assertLessEqual(hi - lo, ISOLATION_WIDTH)
            sign = 1 if side == "lower" else -1
            self.assertGreater(sign * (at_bound(box, lo, side) - THRESHOLD), 0)
            self.assertLess(sign * (at_bound(box, hi, side) - THRESHOLD), 0)
            self.assertLess(polynomial(answer.poly, lo) * polynomial(answer.poly, hi), 0)


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, _, issues = load_bytes(ROOT)
        if issues:
            raise AssertionError(issues)
        cls.batches = read_batches(cls.raw[BATCHES], cls.raw[PERIODS])
        cls.summary, cls.witnesses, cls.drivers = measure(cls.batches)

    def test_years_are_separate_and_first_denominators_exact(self):
        self.assertEqual((len(self.batches), self.summary["batches"], self.summary["fixed"]), (9, 108, 9))
        for (year, model), items in self.batches.items():
            self.assertEqual(len(items), 12)
            self.assertTrue(items[0].fixed)
            self.assertTrue(all(not item.fixed for item in items[1:]))
            self.assertEqual(items[0].proxy, 100_000)
            self.assertEqual(items[0].signal, f"{int(year) - 1}-12-31")
            self.assertTrue(all(item.execution.startswith(year) and item.model == model for item in items))
        self.assertEqual(sum(row["kind"] == "complete" for row in rows(self.raw[PERIODS])), 33)

    def test_input_gap_and_duplicate_do_not_create_partial_annual_turnover(self):
        raw = self.raw[BATCHES].splitlines(keepends=True)
        with self.assertRaises(ArchiveIssue) as missing:
            read_batches(b"".join(raw[:-1]), self.raw[PERIODS])
        self.assertEqual(missing.exception.status, "UNKNOWN")
        with self.assertRaises(ArchiveIssue) as duplicate:
            read_batches(b"".join([*raw, raw[-1]]), self.raw[PERIODS])
        self.assertEqual(duplicate.exception.status, "STOP")

    def test_archived_turnover_and_opposite_cutoff_directions(self):
        baseline = {(row["year"], row["model"]): row["proxy_turnover_pct"] for row in self.summary["annual"]}
        self.assertTrue(F("864.61008") < baseline["2019", "B"] < F("864.61009"))
        self.assertTrue(F("769.00177") < baseline["2021", "M"] < F("769.00179"))
        case_types = Counter(row["contact"]["type"] for row in self.summary["cases"])
        self.assertEqual(case_types, {"ISOLATED": 16, "NO_CONTACT": 11})
        for row in self.summary["cases"]:
            proof = row["contact"]
            side = proof["bound"]
            self.assertEqual(side, "upper" if row["pair"] == "H-M" else "lower")
            if proof["type"] == "NO_CONTACT":
                self.assertFalse(proof["strict_other_side_possible"])
                sign = 1 if side == "lower" else -1
                self.assertGreater(sign * (proof["limit_pp"] - 25), 0)
            else:
                sign = 1 if side == "lower" else -1
                self.assertLessEqual(proof["e_upper"] - proof["e_lower"], ISOLATION_WIDTH)
                self.assertGreater(sign * (proof["bound_at_e_lower_pp"] - 25), 0)
                self.assertLess(sign * (proof["bound_at_e_upper_pp"] - 25), 0)

    def test_b_minus_m_susceptibility_changes_with_linkage(self):
        result = self.summary["vulnerability_b_minus_m"]
        self.assertEqual(result["independent"]["by_increasing_radius"], ["2021", "2020", "2019"])
        self.assertEqual(result["by_date"]["by_increasing_radius"], ["2020", "2021"])
        self.assertEqual(result["by_date"]["no_contact"], ["2019"])
        self.assertEqual(result["common"]["closest_limit_year"], "2021")
        self.assertTrue(F("75.7876") < result["common"]["closest_limit_pp"] < F("75.7877"))
        expected = {("2021", "independent"): (F(".08270"), F(".08271")),
                    ("2020", "by_date"): (F(".88584"), F(".88585"))}
        for row in self.summary["cases"]:
            key = row["year"], row["link"]
            if row["pair"] == "B-M" and key in expected:
                lo, hi = expected[key]
                self.assertLess(lo, row["contact"]["e_lower"])
                self.assertLess(row["contact"]["e_upper"], hi)

    def test_recorded_witnesses_obey_group_errors_and_cross_threshold(self):
        grouped = defaultdict(list)
        for row in self.witnesses:
            key = tuple(row[name] for name in ("year", "pair", "link", "probe"))
            grouped[key].append(row)
        self.assertEqual(len(grouped), 27)
        for (year, pair, link, kind), rows_ in grouped.items():
            self.assertEqual(len(rows_), 24)
            by_group = defaultdict(set)
            total = F()
            for row in rows_:
                delta = row["relative_error"]
                self.assertLessEqual(abs(delta), row["radius"])
                self.assertEqual(row["capital_usd"], row["proxy_usd"] * (1 + delta))
                if row["fixed"]:
                    self.assertEqual(delta, 0)
                else:
                    by_group[row["group"]].add(delta)
                total += (1 if row["model"] == pair[0] else -1) * 100 * row["gross_usd"] / row["capital_usd"]
            self.assertTrue(all(len(errors) == 1 for errors in by_group.values()))
            self.assertEqual(total, rows_[0]["difference_pp"])
            if kind == "strict":
                direction = 1 if pair == "H-M" else -1
                self.assertGreater(direction * (total - 25), 0)

    def test_date_contributions_add_back_to_the_reduction(self):
        screens = {(row["year"], row["link"]): row for row in self.summary["cases"] if row["pair"] == "B-M"}
        groups = defaultdict(list)
        for row in self.drivers:
            groups[row["year"], row["link"]].append(row)
        for key, items in groups.items():
            self.assertEqual(len(items), 12)
            self.assertEqual(items[0]["rank"], 1)
            self.assertEqual(items[0]["execution"], screens[key]["largest_date_reduction"]["execution"])
            for row in items:
                self.assertEqual(row["net_reduction_pp"], row["B_reduction_pp"] + row["M_reduction_pp"])
            screen = screens[key]
            e = items[0]["radius"]
            lower = screen["fixed_pp"] + screen["positive_pp"] / (1 + e) - screen["negative_pp"] / (1 - e)
            self.assertEqual(sum(row["net_reduction_pp"] for row in items), screen["proxy_pp"] - lower)
            first = min(items, key=lambda row: row["execution"])
            self.assertEqual((first["net_reduction_pp"], first["B_error"], first["M_error"]), (0, 0, 0))
        active = screens["2020", "by_date"]["largest_date_reduction"]
        self.assertEqual(active["execution"], "2020-03-02")
        self.assertEqual(active["B_error"], active["M_error"])

    def test_outputs_and_archival_unknown_remain_separate(self):
        files = build(ROOT)
        self.assertEqual(set(files), {"summary.json", "section.md", "witnesses.csv", "drivers.csv"})
        summary = files["summary.json"]
        self.assertEqual((summary["status"], summary["strict_s01_status"], summary["new_trade_commands"]), ("OK", "UNKNOWN", 0))
        parsed = list(csv.DictReader(io.StringIO(files["witnesses.csv"])))
        self.assertEqual(len(parsed), 27 * 24)

    def test_missing_and_changed_pinned_source_keep_status(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.assertEqual(build(root)["summary.json"]["status"], "UNKNOWN")
            corrupt = root / BATCHES
            corrupt.parent.mkdir(parents=True)
            corrupt.write_bytes(b"year,model\n")
            issues = build(root)["summary.json"]["issues"]
            self.assertTrue(any(row["key"] == BATCHES.as_posix() and row["status"] == "STOP" for row in issues))


if __name__ == "__main__":
    unittest.main()
