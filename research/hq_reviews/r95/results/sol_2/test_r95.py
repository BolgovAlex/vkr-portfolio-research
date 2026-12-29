"""Авторские проверки календаря, точных порогов и автономного экрана"""

import csv
from fractions import Fraction
import json
from math import prod
from itertools import combinations
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from exclusions import DELTA_BP, YEAR_FACTOR, classify, exclusion_minima, log_bp
from monthly import DAYS, PAIRS, PANEL, R95, YEARS, build, calculate, drawdown, read_table
from run import AUTHOR_TESTS, run


ROOT = Path(__file__).resolve().parents[5]


class TestMath(unittest.TestCase):
    def test_exact_thresholds_and_adjacent_values(self):
        tiny = Fraction(1, 10**70)
        self.assertEqual(classify(YEAR_FACTOR, 12)["POS_DELTA"], "0")
        self.assertEqual(classify(YEAR_FACTOR + tiny, 12)["POS_DELTA"], "+")
        self.assertEqual(classify(YEAR_FACTOR - tiny, 12)["POS_DELTA"], "-")
        self.assertEqual(classify(1 / YEAR_FACTOR, 12)["NEG_DELTA"], "0")
        self.assertEqual(classify(1 / YEAR_FACTOR - tiny, 12)["NEG_DELTA"], "-")
        self.assertEqual(classify(1 / YEAR_FACTOR + tiny, 12)["NEG_DELTA"], "+")
        self.assertEqual(format(DELTA_BP, ".12f"), "4.156284592533")

    def test_remaining_count_is_the_denominator(self):
        level = Fraction("1.0048")
        self.assertEqual(classify(level, 12)["POS_DELTA"], "-")
        self.assertEqual(classify(level, 11)["POS_DELTA"], "+")
        self.assertGreater(log_bp(level, 11), DELTA_BP)
        with self.assertRaises(ValueError):
            classify(level, 0)

    def test_all_tied_minimal_witnesses_are_kept(self):
        ratios = [Fraction("1.10")] * 2 + [Fraction("0.99")] * 10
        summary, rows = exclusion_minima(ratios)
        sign = next(row for row in summary if row["criterion"] == "SIGN")
        self.assertEqual((sign["min_excluded"], sign["witness_count"], sign["mandatory_months"]), (1, 2, ""))
        witnesses = [r for r in rows if r["criterion"] == "SIGN"]
        self.assertEqual([r["excluded_months"] for r in witnesses], ["01", "02"])
        self.assertEqual({r["remaining_count"] for r in witnesses}, {11})

    def test_impossibility_uses_attained_extremes(self):
        summary, rows = exclusion_minima([Fraction("1.01")] * 12)
        self.assertEqual(rows, [])
        self.assertTrue(all(r["status"] == "IMPOSSIBLE" and r["reason"] == "SINGLE_MONTH_EXTREMA" for r in summary))
        self.assertTrue(all(r["min_single_ratio_q"] == r["max_single_ratio_q"] == Fraction("1.01") for r in summary))

    def test_zero_baseline_sign_and_strict_reversal_differ(self):
        summary, rows = exclusion_minima([Fraction(2), Fraction(1, 2), *[Fraction(1)] * 10])
        self.assertEqual(next(r for r in summary if r["criterion"] == "STRICT_SIGN")["status"], "NOT_APPLICABLE")
        sign_rows = [r for r in rows if r["criterion"] == "SIGN"]
        self.assertEqual([r["excluded_months"] for r in sign_rows], ["01", "02"])
        self.assertEqual({r["retained_sign"] for r in sign_rows}, {"-", "+"})

    def test_drawdown_ties_keep_latest_peak_and_earliest_trough(self):
        values = [("d1", 100), ("d2", 110), ("d3", 110), ("d4", 99), ("d5", 99), ("d6", 110)]
        dd = drawdown(values)
        self.assertEqual((dd.loss, dd.peak, dd.trough), (Fraction("0.1"), "d3", "d4"))
        flat = drawdown([("d1", 100), ("d2", 110)])
        self.assertEqual((flat.loss, flat.peak, flat.trough), (0, None, None))


class TestStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.hashes = calculate(ROOT)
        cls.daily = list(read_table(ROOT / DAYS))
        cls.monthly = list(read_table(ROOT / R95 / "shared/months.csv"))
        cls.panel = {(r["year"], r["pair"]): r for r in cls.tables["panel"]}
        cls.month = {(r["year"], r["pair"], r["month"]): r for r in cls.tables["months"]}

    def altered(self, days=None, months=None):
        data = build(self.daily if days is None else days, self.monthly if months is None else months)
        return {(r["year"],r["pair"]):r for r in data["panel"]}, data

    def test_nine_panel_keys_and_108_exact_monthly_rows(self):
        self.assertEqual(list(self.panel), [(y, f"{a}-{b}") for y in YEARS for a,b in PAIRS])
        self.assertEqual(len(self.month), 108)
        for year in YEARS:
            for a,b in PAIRS:
                pair = f"{a}-{b}"
                row = self.panel[year,pair]
                months = [self.month[year,pair,m] for m in range(1,13)]
                self.assertEqual(prod(r["ratio_q"] for r in months), row["annual_ratio_q"])
                self.assertEqual(row["telescope_status"], "OK")
                self.assertEqual(row["left_positive_months"]+row["left_negative_months"]+row["equal_months"],12)

    def test_pair_products_agree_on_exact_month_values(self):
        for year in YEARS:
            for month in range(1,13):
                bm,bh,hm = (self.month[year,pair,month]["ratio_q"] for pair in ("B-M","B-H","H-M"))
                self.assertEqual(bm,bh*hm)

    def test_boundaries_stay_in_their_own_calendar_year(self):
        self.assertEqual(self.month["2019","B-M",1]["start"],"2018-12-31")
        self.assertEqual(self.month["2020","B-M",12]["end"],"2020-12-31")
        self.assertEqual(self.month["2021","B-M",1]["end"],"2021-01-29")
        for year in YEARS:
            rows = [self.month[year,"B-M",i] for i in range(1,13)]
            self.assertTrue(all(a["end"]==b["start"] for a,b in zip(rows,rows[1:])))

    def test_bad_month_end_keeps_independent_daily_measure(self):
        modified = [dict(r,end="2020-03-30") if (r["year"],r["model"],r["month"])==("2020","B","3") else r
                    for r in self.monthly]
        panel,_ = self.altered(months=modified)
        row = panel["2020","B-M"]
        self.assertEqual(row["status"],"STOP")
        self.assertIsNone(row["mean_bp"])
        self.assertIsNone(row["monthly_dd_diff_q"])
        self.assertEqual(row["dd_diff_q"],self.panel["2020","B-M"]["dd_diff_q"])
        self.assertEqual(panel["2020","H-M"]["status"],"OK")

    def test_missing_interior_day_does_not_invent_full_month(self):
        modified = [r for r in self.daily if (r["year"],r["model"],r["date"])!=("2020","B","2020-03-23")]
        panel,data = self.altered(days=modified)
        row = panel["2020","B-M"]
        self.assertEqual((row["status"],row["known_months"]),("UNKNOWN",11))
        self.assertIsNone(row["dd_diff_q"])
        self.assertIsNone(row["mean_bp"])
        self.assertIsNotNone(row["annual_ratio_q"])
        self.assertEqual(panel["2020","H-M"]["status"],"OK")
        march = next(r for r in data["months"] if (r["year"],r["pair"],r["month"])==("2020","B-M",3))
        self.assertIsNone(march["ratio_q"])
        self.assertIsNotNone(march["right_growth_q"])

    def test_missing_month_and_duplicate_date_have_distinct_statuses(self):
        bare = [r for r in self.monthly if (r["year"],r["model"],r["month"])!=("2019","B","11")]
        panel,_=self.altered(months=bare)
        self.assertEqual(panel["2019","B-M"]["status"],"UNKNOWN")
        self.assertIsNotNone(panel["2019","B-M"]["dd_diff_q"])
        duplicate=next(r for r in self.daily if (r["year"],r["model"],r["date"])==("2019","B","2019-10-24"))
        panel,_=self.altered(days=[*self.daily,duplicate])
        self.assertEqual(panel["2019","B-M"]["status"],"STOP")
        self.assertEqual(panel["2019","H-M"]["status"],"OK")

    def test_only_april_flips_the_2020_B_M_sign_alone(self):
        april = self.month["2020","B-M",4]
        self.assertEqual((april["start"],april["end"]),("2020-03-31","2020-04-30"))
        self.assertEqual(format(april["diff_bp"],".6f"),"326.071107")
        self.assertEqual(format(april["retained_mean_bp"],".6f"),"-2.278102")
        self.assertEqual(april["remaining_months"],11)
        selected = [r for r in self.tables["witnesses"] if (r["year"],r["pair"],r["criterion"])==("2020","B-M","SIGN")]
        self.assertEqual([r["excluded_months"] for r in selected],["04"])

    def test_2021_positive_threshold_requires_the_unique_pair_of_omissions(self):
        ratios = [self.month["2021","B-M",m]["ratio_q"] for m in range(1,13)]
        total = prod(ratios)
        valid = []
        for k in (1, 2):
            for subset in combinations(range(12), k):
                retained = total / prod(ratios[i] for i in subset)
                if retained ** 12 >= YEAR_FACTOR ** (12-k):
                    valid.append(subset)
        self.assertEqual(valid, [(0, 9)])
        output = [r["excluded_months"] for r in self.tables["witnesses"]
                  if (r["year"],r["pair"],r["criterion"]) == ("2021","B-M","POS_DELTA")]
        self.assertEqual(output, ["01|10"])

    def test_other_years_and_equal_weight_range(self):
        for year in ("2019","2021"):
            result = next(r for r in self.tables["sensitivity"]
                          if (r["year"],r["pair"],r["criterion"])==(year,"B-M","SIGN"))
            self.assertEqual(result["min_excluded"],2)
        for year in YEARS:
            self.assertEqual((self.panel[year,"H-M"]["sign"],self.panel[year,"H-M"]["vs_positive_delta"]),("+","-"))
        aggregate = next(r for r in self.tables["across_years"] if r["pair"]=="B-M")
        self.assertEqual(aggregate["years"],3)
        self.assertEqual(format(aggregate["equal_year_mean_bp"],".6f"),"-2.219038")

    def test_all_daily_troughs_missed_and_downsampling_understates(self):
        all_books = self.tables["drawdowns"]
        self.assertEqual(len(all_books),9)
        self.assertTrue(all(r["daily_trough_sampled"]==0 and r["daily_dd_q"]>=r["monthly_dd_q"] for r in all_books))
        b = next(r for r in all_books if (r["year"],r["model"])==("2020","B"))
        self.assertEqual((b["daily_trough"],b["monthly_trough"]),("2020-03-23","2020-03-31"))
        self.assertEqual(format(100*b["underestimate_q"],".6f"),"3.836292")

    def test_log_reports_have_twelve_decimal_places_and_offline_payload(self):
        with TemporaryDirectory() as work:
            folder=Path(work)/"output"
            run(ROOT,folder)
            text=(folder/"months.html").read_text(encoding="utf-8")
            self.assertNotRegex(text,r'<(?:link|script)[^>]+(?:src|href)=')
            self.assertIn("connect-src 'none'",text)
            payload=json.loads(re.search(r'<script type="application/json" id="payload">(.*?)</script>',text,re.S).group(1))
            self.assertEqual(len(payload["views"]),9)
            self.assertTrue(all(len(view["months"])==12 for view in payload["views"].values()))
            with (folder/"panel.csv").open(newline="",encoding="utf-8") as file:
                reader=csv.DictReader(file)
                self.assertEqual(reader.fieldnames[:len(PANEL)],list(PANEL))
                for row in reader:
                    self.assertRegex(row["mean_bp"],r'^-?\d+\.\d{12}$')
            summary=json.loads((folder/"summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["strict_S01"],"UNKNOWN")
        count=sum(len(unittest.defaultTestLoader.getTestCaseNames(cls)) for cls in (TestMath,TestStudy))
        self.assertEqual(count,AUTHOR_TESTS)
