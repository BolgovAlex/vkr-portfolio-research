import json
import shutil
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from comparison import zero_contacts
from ledger import END, FEES, JAN_END, START, load_events, load_levels, open_by_date
from manuscript import get_row, write_manuscript
from run import INPUTS, analyse, read_inputs

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
VZ = "2020-01-09/CUSIP.92343V104"
PAYX = "2020-01-31/CUSIP.704326107"


class TestRightsComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = read_inputs(ROOT)
        cls.results = analyse(cls.tables)

    def test_income_preserves_right_movements(self):
        expected = {
            "B": (116_770_000, 93_020_000, 23_750_000, 6, 5),
            "H": (257_420_000, 171_120_000, 86_300_000, 6, 4),
            "M": (255_370_000, 172_970_000, 82_400_000, 6, 4),
        }
        fields = ("earned_micro", "paid_micro", "open_micro", "open_count", "zero_open_count")
        for row in self.results["income"]:
            self.assertEqual(row["opening_micro"] + row["earned_micro"], row["paid_micro"] + row["open_micro"])
            self.assertEqual(row["paid_micro"], row["paid_on_opening_micro"] + row["paid_on_new_micro"])
            if row["period"] == "FULL":
                self.assertEqual(tuple(row[k] for k in fields), expected[row["model"]])
            if row["period"] == "FEB":
                self.assertEqual(row["paid_on_opening_micro"], row["opening_micro"])
                self.assertEqual(row["paid_on_new_micro"], 0)
        payments = self.results["income_by_event"]
        r_jan = get_row(payments, fee_bp=10, pair="B-M", period="JAN", event_key=VZ)
        r_feb = get_row(payments, fee_bp=10, pair="B-M", period="FEB", event_key=VZ)
        self.assertEqual((r_jan["earned_micro"], r_jan["paid_micro"], r_jan["open_micro"]), (-79_950_000, 0, -79_950_000))
        self.assertEqual((r_feb["earned_micro"], r_feb["paid_on_opening_micro"], r_feb["open_micro"]), (0, -79_950_000, 0))

    def test_open_cutoffs_and_daily_reconciliation(self):
        dates, levels = load_levels(self.tables["daily"])
        events = load_events(self.tables["rights"], self.tables["positions"], dates)
        active = open_by_date(events, dates, levels)
        self.assertEqual(len(dates), 41)
        self.assertEqual((len(active[START]), len(active[JAN_END]), len(active[END])), (0, 3, 6))
        self.assertNotIn(VZ, {e.key for e in active["2020-01-08"]})
        self.assertIn(VZ, {e.key for e in active["2020-01-09"]})
        self.assertIn(VZ, {e.key for e in active[JAN_END]})
        self.assertNotIn(VZ, {e.key for e in active["2020-02-03"]})
        self.assertEqual(len(self.results["daily_accounts"]), 246)
        self.assertEqual(len(self.results["daily_pairs"]), 246)
        for row in self.results["daily_accounts"]:
            self.assertEqual(row["payment_proxy_micro"], row["mark_micro"] - row["rights_micro"])

    def test_february_uses_both_boundaries_and_correct_logs(self):
        months = self.results["monthly_pairs"]
        jan, feb, full = (get_row(months, fee_bp=10, pair="B-M", period=p) for p in ("JAN", "FEB", "FULL"))
        self.assertEqual((jan["mark_gap_micro"], jan["payment_proxy_gap_micro"]), (-13_278_490, 66_671_510))
        self.assertEqual((feb["mark_gap_micro"], feb["payment_proxy_gap_micro"], feb["final_only_gap_micro"]),
                         (2_234_593_200, 2_213_293_200, 2_293_243_200))
        self.assertEqual(feb["final_only_minus_proper_micro"], 79_950_000)
        self.assertEqual(full["mark_gap_micro"], 2_221_314_710)
        for base in ("mark", "payment_proxy"):
            self.assertEqual(jan[f"{base}_gap_micro"] + feb[f"{base}_gap_micro"], full[f"{base}_gap_micro"])
            self.assertLess(abs(jan[f"{base}_gap_bp"] + feb[f"{base}_gap_bp"] - full[f"{base}_gap_bp"]), Decimal("1e-22"))
        self.assertEqual(feb["payment_proxy_effect_bp"].quantize(Decimal("0.000000000001")), Decimal("-1.643285541629"))
        self.assertEqual(full["mean_payment_proxy_effect_bp"].quantize(Decimal("0.000000000001")), Decimal("3.077477031509"))

    def test_crossings_and_peaks(self):
        expected_dates = ["2020-01-10", "2020-01-13", "2020-01-23", "2020-01-31"]
        for fee in FEES:
            for pair in ("B-H", "H-M", "B-M"):
                rows = [r for r in self.results["daily_pairs"] if r["fee_bp"] == fee and r["pair"] == pair]
                reversals = [r["end"] for r in rows if r["mark_gap_micro"] * r["payment_proxy_gap_micro"] < 0]
                self.assertEqual(reversals, [] if pair == "H-M" else expected_dates)
        peak = get_row(self.results["max_distortion"], fee_bp=10, pair="B-M", period="FULL",
                       peak_measure="payment_proxy_effect_bp")
        self.assertEqual((peak["end"], peak["payment_proxy_effect_micro"]), ("2020-01-09", 79_950_000))
        self.assertEqual(peak["payment_proxy_effect_bp"].quantize(Decimal("0.000000000001")), Decimal("8.011512575813"))
        feb = get_row(self.results["max_distortion"], fee_bp=10, pair="B-M", period="FEB",
                      peak_measure="payment_proxy_effect_bp")
        self.assertEqual((feb["end"], feb["payment_proxy_effect_micro"]), ("2020-02-03", -79_950_000))
        crossing = zero_contacts(zip("abcdef", (1, 0, 0, -1, 1, 0)))
        self.assertEqual([(r["kind"], r["from_date"], r["to_date"]) for r in crossing],
                         [("EQUAL_CLOSES", "b", "c"), ("CROSS_VIA_EQUAL_CLOSE", "a", "d"),
                          ("CROSS_BETWEEN_CLOSES", "d", "e"), ("EQUAL_CLOSES", "f", "f")])

    def test_minimal_common_omission_changes_two_pairs(self):
        rows = self.results["omission_witnesses"]
        for pair, after in (("B-H", 1_735_140), ("B-M", 10_321_510)):
            witness = get_row(rows, fee_bp=10, pair=pair, criterion="MIN_OMISSIONS_REVERSAL")
            self.assertEqual((witness["date"], witness["omitted_keys"], witness["omitted_count"]), ("2020-01-10", VZ, 1))
            self.assertEqual(witness["resulting_gap_micro"], after)
            self.assertEqual(tuple(witness[f"{m}_after_omission_micro"] for m in "BHM"),
                             (99_856_857_460, 99_855_122_320, 99_846_535_950))
        self.assertTrue(all(not r["attainable"] for r in rows if r["criterion"] == "MIN_OMISSIONS_TIE"))

    def test_no_order_change_for_history_and_markowitz(self):
        for fee, lower, near in ((3, 16_911, 582_258), (10, 56_370, 680_860)):
            margin = [r["min_signed_margin_micro"] for r in self.results["omission_daily"]
                      if r["fee_bp"] == fee and r["pair"] == "H-M" and r["baseline_sign"]]
            self.assertEqual((len(margin), min(margin)), (40, lower))
            rows = self.results["omission_witnesses"]
            bound = get_row(rows, fee_bp=fee, pair="H-M", criterion="WORST_SIGNED_MARGIN")
            self.assertEqual((bound["date"], bound["signed_margin_micro"]), ("2020-01-02", lower))
            material = get_row(rows, fee_bp=fee, pair="H-M", criterion="NEAREST_EQUALITY_WITH_PAIR_EFFECT")
            self.assertEqual((material["date"], material["omitted_keys"], material["signed_margin_micro"]),
                             ("2020-02-03", PAYX, near))

    def test_bad_hash_publishes_stop_and_unknown_in_requested_output(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            source = root / INPUTS
            shutil.copytree(ROOT / INPUTS, source)
            with (source / "rights.csv").open("ab") as stream:
                stream.write(b"\n")
            output = Path(tmp) / "out"
            cmd = (sys.executable, "-I", "-B", str(HERE / "run.py"), str(root), str(output))
            result = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual([p.name for p in output.iterdir()], ["status.json"])
            status = json.loads((output / "status.json").read_text())
            self.assertEqual((status["calculation"], status["result"], status["actual_spendability"]),
                             ("STOP", "UNKNOWN", "UNKNOWN"))
            self.assertIn("хеш входа", status["reason"])

    def test_assembly_materials(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            write_manuscript(work, self.results)
            section = (work / "section.md").read_text()
            self.assertTrue(section.startswith("## "))
            self.assertTrue(300 <= len(section.split()) <= 550)
            self.assertEqual(section.count("](figure.svg)"), 1)
            self.assertIn("2 221,31", section)
            self.assertIn("фактического брокерского зачисления", (work / "defense.md").read_text())
            svg = ElementTree.parse(work / "figure.svg").getroot()
            texts = svg.findall(".//{http://www.w3.org/2000/svg}text")
            self.assertTrue(1100 <= int(svg.get("width")) <= 1300)
            self.assertTrue(all(int(n.get("font-size")) >= 16 for n in texts))
