from copy import deepcopy
import csv
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from capital import KEY, MODELS, PAIRS, WINDOWS, YEARS, grid, parse_book
from geometry import Affine, ONE, ZERO, axis_threshold, corners, dimension, joint_region, leader_set, sign_region, sign_set
import run


def linear(a, b=0, c=0):
    return Affine(F(a), F(b), F(c))


class ExactGeometryTests(unittest.TestCase):
    def test_sign_set_includes_only_achievable_endpoints_and_strict_values(self):
        for lo, hi, answer in ((-4, -2, "-"), (-4, 0, "-,0"), (0, 0, "0"), (0, 4, "0,+"),
                               (2, 4, "+"), (-1, 1, "-,0,+")):
            with self.subTest(lo=lo, hi=hi):
                self.assertEqual(sign_set(F(lo), F(hi)), answer)

    def test_rectangle_extremes_attained_without_sampling(self):
        fn = linear(1, -3, 5)
        lo, hi, p, q = corners(fn)
        self.assertEqual((lo, hi), (-2, 6))
        self.assertEqual((p, q), ((ONE, ZERO), (ZERO, ONE)))

    def test_diagonal_intersections_and_witnesses_are_exact(self):
        fn = linear(0, 1, -1)
        closed, equal = sign_region(fn, "0")
        self.assertEqual(closed, ((ZERO, ZERO), (ONE, ONE)))
        self.assertEqual(equal, (F(1, 2), F(1, 2)))
        self.assertEqual(dimension(closed), 1)
        for expected, direction in (("+", 1), ("-", -1)):
            vertices, p = sign_region(fn, expected)
            self.assertEqual(dimension(vertices), 2)
            self.assertGreater(fn(*p) * direction, 0)

    def test_boundary_point_equality_with_one_strict_sign(self):
        fn = linear(0, 1, 1)
        points, equal = sign_region(fn, "0")
        self.assertEqual((points, equal), (((ZERO, ZERO),), (ZERO, ZERO)))
        self.assertEqual(dimension(points), 0)
        self.assertIsNone(sign_region(fn, "-")[1])
        self.assertGreater(fn(*sign_region(fn, "+")[1]), 0)

    def test_identical_books_have_equal_region_but_no_strict_witness(self):
        fn = linear(0)
        self.assertEqual(dimension(sign_region(fn, "0")[0]), 2)
        self.assertIsNone(sign_region(fn, "+")[1])
        self.assertIsNone(sign_region(fn, "-")[1])

    def test_three_way_tie_uses_one_point(self):
        functions = {"H": linear(0, 1), "B": linear(0, 0, 1), "M": linear(F(1, 2))}
        closed, witness = joint_region(functions, ("H", "B", "M"))
        self.assertEqual(closed, ((F(1, 2), F(1, 2)),))
        self.assertEqual(leader_set(functions, *witness), ("H", "B", "M"))

    def test_nonempty_weak_region_cannot_certify_a_strict_leader(self):
        functions = {"H": linear(1), "B": linear(1), "M": linear(0, 1)}
        closed, witness = joint_region(functions, ("H",))
        self.assertEqual(dimension(closed), 2)
        self.assertIsNone(witness)
        self.assertEqual(leader_set(functions, *joint_region(functions, ("H", "B"))[1]), ("H", "B"))

    def test_threshold_outside_constant_and_touching(self):
        self.assertEqual(axis_threshold(F(1), F(0)), ("CONSTANT_SIGN", None))
        self.assertEqual(axis_threshold(F(0), F(0)), ("ALL_EQUAL", None))
        self.assertEqual(axis_threshold(F(2), F(-1)), ("OUTSIDE_SQUARE", F(2)))
        self.assertEqual(axis_threshold(F(1), F(-1)), ("IN_SQUARE", F(1)))


class WindowDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = run.read(ROOT)
        cls.books, anomalies = grid(cls.raw)
        cls.capital, cls.panel, cls.regions, cls.thresholds, cls.leaders, cls.report = run.analyze(cls.books, anomalies)

    def find(self, rows, year, window, item, name):
        return next(r for r in rows if (r["year"], r["window"], r[name]) == (year, window, item))

    def test_pinned_input_manifest_and_panel_full_year_first(self):
        self.assertEqual(len(run.versions(ROOT)["sha256"]), 8)
        actual = [(r["year"], r["window"], r["pair"]) for r in self.panel]
        wanted = [(y, w, a + "-" + b) for w in WINDOWS for y in YEARS for a, b in PAIRS]
        self.assertEqual(actual, wanted)
        self.assertTrue(all(r["status"] == "OK" for r in self.panel))
        self.assertEqual(len(self.capital), 135)

    def test_own_core_denominators_are_distinct_and_end_components_exact(self):
        group = self.books["2020", "CORE"]
        self.assertEqual({group[m].amounts["start_usd"] for m in MODELS},
                         {F("99976.373437"), F("99976.176238"), F("99976.370785")})
        for row in self.capital:
            self.assertEqual(sum(row[k] for k in ("cash_usd", "sales_usd", "rights_usd", "equity_usd")), row["end_usd"])
            self.assertEqual(row["low_g_q"] + row["sales_g_q"] + row["rights_g_q"], row["full_g_q"])

    def test_annual_main_pair_strict_negative_positive_negative(self):
        expected = ("-", "+", "-")
        for year, direction in zip(YEARS, expected, strict=True):
            r = self.find(self.panel, year, "YEAR", "B-M", "pair")
            self.assertEqual((r["sign_set"], r["shared_sign_set"]), (direction, direction))
            self.assertFalse(any(r[k] for k in ("low_is_equal", "high_is_equal", "shared_low_is_equal",
                                               "shared_high_is_equal")))
        self.assertEqual(self.find(self.panel, "2020", "YEAR", "B-M", "pair")["full_diff_q"],
                         F("3546.165276") / 100000)

    def test_shared_ranges_contained_and_width_reduction_attributable(self):
        for r in self.panel:
            left, right = r["pair"].split("-")
            a, b = (self.books[r["year"], r["window"]][m].affine for m in (left, right))
            self.assertEqual(r["low_diff_q"], a(0, 0) - b(1, 1))
            self.assertEqual(r["high_diff_q"], a(1, 1) - b(0, 0))
            self.assertLessEqual(r["low_diff_q"], r["shared_low_diff_q"])
            self.assertGreaterEqual(r["high_diff_q"], r["shared_high_diff_q"])
            self.assertEqual(r["width_removed_by_common_q"], 2 * (min(a.sales, b.sales) + min(a.rights, b.rights)))
            self.assertEqual(r["full_diff_q"], r["base_diff_q"] + r["sales_diff_q"] + r["rights_diff_q"])

    def test_exact_core_example_and_extent_of_reversals(self):
        counter = {r["window"]: r for r in self.report["window_counts"]}
        self.assertEqual(tuple(counter[w]["independent_reversals"] for w in ("YEAR", "CORE", "ALL")), (0, 9, 109))
        self.assertEqual(tuple(counter[w]["shared_reversals"] for w in ("YEAR", "CORE", "ALL")), (0, 2, 54))
        self.assertEqual((counter["ALL"]["independent_endpoints_equal"], counter["ALL"]["shared_endpoints_equal"]), (0, 0))
        self.assertEqual((self.report["largest_loss_of_certainty"]["year"],
                          self.report["largest_loss_of_certainty"]["window"]), ("2020", "CORE"))

    def test_region_witnesses_match_the_sign_and_bounds(self):
        bounds = {(r["year"], r["window"], r["pair"]): r for r in self.panel}
        witnessed = {}
        for r in self.regions:
            if r["status"] != "OK":
                continue
            key = (r["year"], r["window"], r["pair"])
            witnessed.setdefault(key, []).append(r["sign"])
            lo = bounds[key]["shared_low_diff_q"]
            hi = bounds[key]["shared_high_diff_q"]
            self.assertLessEqual(lo, r["diff_q"])
            self.assertLessEqual(r["diff_q"], hi)
            self.assertEqual(r["left_g_q"] - r["right_g_q"], r["diff_q"])
        self.assertEqual({k: ",".join(v) for k, v in witnessed.items()},
                         {k: v["shared_sign_set"] for k, v in bounds.items()})

    def test_2020_core_threshold_bm_is_earlier_than_bh_but_m_never_leads(self):
        a = self.find(self.thresholds, "2020", "CORE", "B-M", "pair")
        h = self.find(self.thresholds, "2020", "CORE", "B-H", "pair")
        m = self.find(self.thresholds, "2020", "CORE", "H-M", "pair")
        bm = a["sales_at_rights_1_q"]
        bh = h["sales_at_rights_1_q"]
        self.assertEqual(bm, F(4913425575440080402765, 5223064609275083616188))
        self.assertEqual(bh, F(565518391344182678841, 597628667365702390106))
        self.assertLess(bm, F(943, 1000))
        self.assertLess(F(943, 1000), bh)
        self.assertEqual(m["sales_at_rights_1_status"], "OUTSIDE_SQUARE")
        functions = {name: book.affine for name, book in self.books["2020", "CORE"].items()}
        self.assertEqual(leader_set(functions, F(943, 1000), 1), ("H",))
        self.assertGreater(functions["B"](F(943, 1000), 1), functions["M"](F(943, 1000), 1))
        self.assertEqual(leader_set(functions, bh, 1), ("H", "B"))

    def test_all_joint_witnesses_use_the_same_two_factors(self):
        successes = [r for r in self.leaders if r["status"] == "OK"]
        self.assertEqual(len(successes), 8)
        self.assertEqual(len(self.leaders), 42)
        for r in successes:
            point = r["sales_witness_q"], r["rights_witness_q"]
            funcs = {m: b.affine for m, b in self.books[r["year"], r["window"]].items()}
            self.assertEqual("=".join(leader_set(funcs, *point)), r["leader_set"])
            self.assertEqual([funcs[m](*point) for m in MODELS], [r[f"{m}_g_q"] for m in MODELS])

    def test_missing_rights_keeps_nominal_comparison_and_independent_pair(self):
        raw = deepcopy(self.raw)
        row = self.find(raw, "2020", "CORE", "H", "model")
        row["rights_usd"] = ""
        books, anomalies = grid(raw)
        _, panel, _, _, leaders, report = run.analyze(books, anomalies)
        damaged = self.find(panel, "2020", "CORE", "B-H", "pair")
        unaffected = self.find(panel, "2020", "CORE", "B-M", "pair")
        self.assertEqual((damaged["status"], unaffected["status"], report["status"]), ("UNKNOWN", "OK", "UNKNOWN"))
        self.assertNotIn("low_diff_q", damaged)
        self.assertEqual(damaged["full_diff_q"], self.find(self.panel, "2020", "CORE", "B-H", "pair")["full_diff_q"])
        self.assertTrue(all(r["status"] == "UNKNOWN" for r in leaders if (r["year"], r["window"]) == ("2020", "CORE")))

    def test_negative_or_mismatched_component_refuses_only_dependent_rows(self):
        row = self.find(deepcopy(self.raw), "2019", "YEAR", "M", "model")
        for bad, reason in (("-1", "NEGATIVE_RIGHTS_USD"), ("12345", "NAV_COMPONENT_MISMATCH")):
            with self.subTest(reason=reason):
                altered = parse_book(("2019", "YEAR", "M"), {**row, "rights_usd": bad})
                h = self.books["2019", "YEAR"]["H"]
                p = run.compare(h, altered)[0]
                self.assertEqual(p["status"], "STOP")
                self.assertIn(reason, p["reason"])
                self.assertNotIn("low_diff_q", p)
                self.assertIsNotNone(p["full_diff_q"])

    def test_missing_book_and_duplicate_are_not_treated_as_zero(self):
        subset = [r for r in self.raw if (r["year"], r["window"], r["model"]) != ("2019", "YEAR", "H")]
        dup = self.find(self.raw, "2021", "CORE", "M", "model")
        grids, anomalies = grid([*subset, dup])
        _, pairs, _, _, _, _ = run.analyze(grids, anomalies)
        self.assertEqual(len(pairs), 135)
        missing = self.find(pairs, "2019", "YEAR", "B-H", "pair")
        self.assertEqual((missing["status"], missing["full_diff_q"]), ("UNKNOWN", None))
        self.assertIn("MISSING_BOOK_ROW", missing["reason"])
        self.assertEqual(self.find(pairs, "2021", "CORE", "H-M", "pair")["status"], "STOP")

    def test_conflicting_dates_for_pair_require_stop(self):
        raw = deepcopy(self.raw)
        self.find(raw, "2019", "CORE", "H", "model")["end"] = "2019-12-03"
        books, _ = grid(raw)
        a, b = books["2019", "CORE"]["B"], books["2019", "CORE"]["H"]
        row = run.compare(a, b)[0]
        self.assertEqual(row["status"], "STOP")
        self.assertIsNone(row["full_diff_q"])
        self.assertIn("PAIR_DATES_MISMATCH", row["reason"])


class ProgramTests(unittest.TestCase):
    def test_outputs_contract_rational_keys_and_plot(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "output"
            run.run(ROOT, target)
            self.assertEqual(len(list(target.iterdir())), 9)
            with (target / "panel.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                data = list(reader)
                self.assertEqual(tuple(reader.fieldnames)[:6], (*KEY, "pair", "status"))
            self.assertEqual(len(data), 135)
            for row in data:
                for k, v in row.items():
                    if k.endswith("_q") and v:
                        self.assertEqual(str(F(v)), v)
            figure = ElementTree.parse(target / "leaders.svg").getroot()
            self.assertEqual(figure.attrib["viewBox"], "0 0 880 372")
            self.assertEqual(len(list(figure.iter("{http://www.w3.org/2000/svg}polygon"))), 4)
            section = (target / "section.md").read_text(encoding="utf-8")
            self.assertIn("0,946270522525", section)
            self.assertIn("53799,265377", section)
            self.assertIn("UNKNOWN", section)

    def test_cli_writes_stop_on_mismatched_hash(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            p = root / run.R94
            p.mkdir(parents=True)
            relative = run.R94 / "wrong.csv"
            (root / relative).write_text("wrong\n", encoding="utf-8")
            (p / "sol_3.sha256").write_text(f"{'0' * 64}  {relative}\n", encoding="utf-8")
            target = root / "output"
            proc = subprocess.run([sys.executable, "-I", "-B", str(ROLE / "run.py"), str(root), str(target)],
                                  capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 1)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "STOP")
            self.assertEqual(report["issues"], [{"key": relative.as_posix(), "reason": "INPUT_HASH_MISMATCH"}])


if __name__ == "__main__":
    unittest.main()
