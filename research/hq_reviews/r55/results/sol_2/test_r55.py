from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ledger import BASE_FEE, read_days, read_packages, trajectory
from risk import max_drawdown, polynomial_extrema
from run import INPUTS, calculate, load_pinned, run


ROOT = HERE.parents[4]


class TariffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load_pinned(ROOT)
        cls.tables, _ = calculate(cls.inputs)
        cls.daily = {(r["model"], r["fee_bp"], r["date"]): r for r in cls.tables["daily.csv"]}

    def test_baseline_and_exact_nav_reconciliation(self):
        self.assertEqual(len(self.daily), 738)
        fields = ("cash_micro", "pending_micro", "rights_micro", "equity_micro", "nav_micro")
        for expected in self.inputs["days.csv"]:
            book, day = expected["model"], expected["date"]
            actual = self.daily[book, BASE_FEE, day]
            self.assertEqual(tuple(actual[k] for k in fields), tuple(int(expected[k]) for k in fields))
        for row in self.daily.values():
            self.assertEqual(row["nav_micro"], sum(row[k] for k in fields[:-1]))
            self.assertEqual(row["nav_micro"] - row["nav_at_3_micro"],
                             (3 - row["fee_bp"]) * row["cumulative_u"])

    def test_sale_fee_stays_pending_until_first_available_day(self):
        rows = {(r["date"], r["model"], r["fee_bp"]): r for r in self.tables["fee_bridge.csv"]}
        execution = rows["2020-02-03", "B", 10]
        release = rows["2020-02-06", "B", 10]
        self.assertEqual((execution["cash_delta_micro"], execution["pending_delta_micro"],
                          execution["nav_delta_micro"]), (-68793319, -36542639, -105335958))
        self.assertEqual((release["release_cash_effect_micro"], release["release_pending_effect_micro"],
                          release["nav_delta_micro"]), (-36542639, 36542639, -105335958))
        self.assertEqual((release["cash_delta_micro"], release["pending_delta_micro"]),
                         (-105335958, 0))

    def test_threshold_equality_and_first_infeasible_signal_are_exact(self):
        days = read_days(self.inputs["days.csv"])
        packages = read_packages(self.inputs["trades.csv"])
        expected = {"H": Fraction(439970000, 9958051), "B": Fraction(521690000, 9949879),
                    "M": Fraction(3833840, 79633)}
        for book, threshold in expected.items():
            row = next(r for r in self.tables["thresholds.csv"]
                       if r["model"] == book and r["target"] == "PREFIX")
            self.assertEqual(row["fee_bp"], threshold)
            self.assertEqual(row["upper_inclusive"], "YES")
            if threshold <= 50:
                path, reserves, _ = trajectory(book, threshold, days[book], packages[book])
                self.assertEqual((reserves[1]["free_micro"], path[-1]["status"]), (0, "FIXED"))
            else:
                self.assertEqual((row["domain_to_bp"], self.daily[book, 50, "2020-02-28"]["status"]),
                                 (50, "FIXED"))
            if threshold < 50:
                path, reserves, _ = trajectory(book, threshold + Fraction(1, 1000000),
                                               days[book], packages[book])
                signal = next(r for r in path if r["date"] == "2020-01-31")
                self.assertLess(reserves[1]["free_micro"], 0)
                self.assertEqual((signal["status"], signal["valuation_status"]), ("PRO_FORMA", "FIXED"))
                self.assertEqual(path[-1]["status"], "PRO_FORMA")
        common = next(r for r in self.tables["thresholds.csv"]
                      if (r["model"], r["target"]) == ("ALL", "PREFIX"))
        self.assertEqual((common["binding_model"], common["fee_bp"]), ("H", expected["H"]))

    def test_funding_at_limit_not_at_cheaper_fill(self):
        first = {r["model"]: r for r in self.tables["first_failure.csv"]}
        self.assertEqual(first["B"]["status"], "NO_SHORTFALL_IN_GRID")
        for book, topup, fill_free in (("H", 57932550, 892355250), ("M", 18476250, 939600300)):
            row = first[book]
            self.assertEqual((row["fee_bp"], row["signal"]), (50, "2020-01-31"))
            self.assertEqual((row["needed_limit_topup_micro"], row["needed_fill_topup_micro"],
                              row["fill_free_micro"], row["fill_funding"]), (topup, 0, fill_free, "FITS"))
            signal = self.daily[book, 50, "2020-01-31"]
            self.assertEqual((signal["status"], signal["valuation_status"]), ("PRO_FORMA", "FIXED"))

    def test_third_gate_does_not_change_prefix(self):
        bounds = [r for r in self.tables["thresholds.csv"] if r["target"] == "THIRD_RESERVE"]
        self.assertTrue(all(r["scope"] == "PREPARATION_ONLY" and r["submission"] == "STOP" for r in bounds))
        jointly = next(r for r in bounds if r["model"] == "ALL")
        self.assertEqual(jointly["fee_bp"], Fraction(475850000, 20402471))
        rows = [r for r in self.tables["next.csv"] if r["fee_bp"] == 25]
        self.assertEqual({r["model"]: r["funding"] for r in rows},
                         {"H": "FITS", "B": "SHORTFALL", "M": "SHORTFALL"})
        self.assertTrue(all(r["prefix_status"] == "FIXED" and r["submission"] == "STOP" for r in rows))

    def test_drawdown_ties_and_quadratic_vertex(self):
        sample = [{"date": str(i), "nav_micro": value}
                  for i, value in enumerate((100, 120, 120, 90, 90, 130))]
        risk, top, bottom = max_drawdown(sample)
        self.assertEqual((risk, top["date"], bottom["date"]), (Fraction(1, 4), "1", "3"))
        minimum, maximum = polynomial_extrema((2, -4, 1))
        self.assertEqual((minimum, maximum), ((-2, 2), (2302, 50)))

    def test_continuous_dominant_pairs_and_monotonic_gaps(self):
        peaks = {r["model"]: r["peak"] for r in self.tables["drawdown_curve.csv"]}
        self.assertEqual(peaks, {"H": "2020-01-28", "B": "2020-02-14", "M": "2020-01-28"})
        for row in self.tables["drawdown_proof.csv"]:
            self.assertEqual((row["other_pairs_checked"], row["trough"]), (860, "2020-02-28"))
            self.assertGreater(row["least_numerator"], 0)
        gaps = {r["pair"]: r for r in self.tables["drawdown_gap_curves.csv"]}
        self.assertGreater(gaps["H-M"]["derivative_numerator_min"], 0)
        self.assertLess(gaps["B-M"]["derivative_numerator_max"], 0)
        self.assertGreater(gaps["H-M"]["gap_at_50"], gaps["H-M"]["gap_at_0"])
        self.assertLess(gaps["B-M"]["gap_at_50"], gaps["B-M"]["gap_at_0"])

    def test_final_only_shortcut_overstates_at_ten(self):
        for row in self.tables["drawdown.csv"]:
            if row["fee_bp"] == 10:
                self.assertGreater(row["terminal_only_depth"], row["depth"])
                self.assertEqual(row["status"], "FIXED")
            if row["fee_bp"] == 3:
                self.assertEqual(row["terminal_only_error"], 0)
        book = next(r for r in self.tables["drawdown.csv"] if r["model"] == "B" and r["fee_bp"] == 10)
        self.assertTrue(Fraction(533, 10000) < book["depth"] < Fraction(534, 10000))

    def test_run_repeats_bytes_and_scope(self):
        with TemporaryDirectory() as work:
            fresh = Path(work) / "out"
            self.assertEqual(run(ROOT, fresh), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in fresh.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in fresh.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["submission"], status["cash_available"]),
                             ("PASS", "STOP", "UNKNOWN"))
            picture = ElementTree.parse(fresh / "fees_and_drawdown.svg").getroot()
            labels = {"".join(e.itertext()) for e in picture if e.tag.endswith("}text")}
            self.assertTrue({"Остаток после второго резерва", "5,36%", "6,01%"} <= labels)

    def test_changed_input_stops_with_artifact(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            changed = root / INPUTS[0]
            changed.parent.mkdir(parents=True)
            changed.write_bytes((ROOT / INPUTS[0]).read_bytes() + b"\n")
            fresh = root / "out"
            self.assertEqual(run(root, fresh), 2)
            self.assertEqual({p.name for p in fresh.iterdir()}, {"status.json", "output.sha256"})
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["market_execution"]), ("STOP", "UNKNOWN"))
            self.assertIn("Хеш входа не совпал", status["reason"])


if __name__ == "__main__":
    unittest.main()
