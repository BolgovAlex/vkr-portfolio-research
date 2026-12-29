"""Авторские проверки источников, разложения и автономного HTML"""

import csv
from decimal import Decimal
from fractions import Fraction
import json
from math import prod
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from evidence import BRIDGE, COMMON, DEC30, DEC31, PAIRS, R96, ROLE, Issue, Sources, calculate, decompose, log_bp
from run import AUTHOR_TESTS, CLAIMS, bridge_output, claim_rows, defense, html_payload, run


ROOT = Path(__file__).resolve().parents[5]


def copy_inputs(target, *, absent=None, changed=None):
    """Отдельная копия описи. Оригинальные источники используются только для чтения"""
    relative = Path(R96) / "sol_2.sha256"
    files = (ROOT / relative).read_text(encoding="utf-8").splitlines()
    for name in [relative.as_posix(), *(line.split(maxsplit=1)[1] for line in files)]:
        if name == absent:
            continue
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if name == changed:
            dest.write_bytes((ROOT / name).read_bytes() + b"\n")
        else:
            dest.symlink_to(ROOT / name)


class TestEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = calculate(ROOT)
        cls.rows = {row["pair"]:row for row in bridge_output(cls.data)}
        cls.raw = Sources(ROOT).table(BRIDGE, ("pair",))

    def test_exact_date_and_version_steps_for_all_pairs(self):
        expected = {"B-M": ("2.140435","-540.56"), "B-H": ("8.465939","-529.1"), "H-M": ("-6.325504","-11.46")}
        for pair in PAIRS:
            row = self.rows[pair]
            self.assertEqual((row["common_date"],row["archive_final_date"]),(DEC30,DEC31))
            self.assertEqual(row["version_change_usd"],Decimal(expected[pair][0]))
            self.assertEqual(row["last_day_usd"],Decimal(expected[pair][1]))
            self.assertEqual(row["common_30_usd"]-row["archive_31_usd"],
                             row["version_change_usd"]-row["last_day_usd"])

    def test_dates_and_additivity_in_log_bp(self):
        b = self.rows["B-M"]
        self.assertEqual(b["common_30_bp"],Decimal("350.145885889"))
        self.assertEqual(b["archive_30_bp"],Decimal("349.859801323"))
        self.assertEqual(b["last_day_bp"].quantize(Decimal(".000000001")),Decimal("-48.847816613"))
        self.assertEqual(b["common30_minus_archive31_bp"].quantize(Decimal(".000000001")),Decimal("49.133901179"))
        for field in ("version_change_bp","last_day_bp","archive_31_bp","common30_minus_archive31_bp"):
            a,h,m = (self.rows[pair][field] for pair in ("B-H","H-M","B-M"))
            self.assertLessEqual(abs(a+h-m),Decimal("0.000000003"))

    def test_commission_and_common_source_are_distinct_from_static_scenario(self):
        common = self.data["common"]
        self.assertEqual(common["date"],DEC30)
        self.assertEqual((common["start_usd"],common["transitions"],common["fee_bp"],self.data["archive_fee_bp"]),
                         (100000,252,3,3))
        self.assertEqual(common["exact_bm_usd"],Decimal("4088.865711"))
        adjusted = self.data["views"]["2020","B-M"]["static_10bp_mean"]
        self.assertEqual(adjusted,Decimal("23.942260879891"))
        self.assertNotEqual(adjusted,self.data["views"]["2020","B-M"]["mean_bp"])

    def test_independent_archive_nav_and_logs(self):
        anchor = self.data["annual"]["2020","B-M"]
        self.assertEqual(anchor["left_nav_usd"]-anchor["right_nav_usd"],Decimal("3546.165276"))
        outcome = log_bp(Decimal("119590.087005"),Decimal("116043.921729"))
        self.assertLess(abs(outcome-anchor["annual_bp"]),Decimal("0.000000000001"))
        self.assertEqual(len(self.data["annual"]),9)

    def test_year_boundaries_and_chart_rows(self):
        for (year,pair), view in self.data["views"].items():
            months = view["months"]
            self.assertEqual(len(months),12)
            self.assertEqual((months[0]["start"],months[-1]["end"]),(f"{int(year)-1}-12-31",f"{year}-12-31"))
            self.assertTrue(all(left["end"]==right["start"] for left,right in zip(months,months[1:])))
            anchor = self.data["annual"][year,pair]
            self.assertEqual(prod(row["ratio_q"] for row in months),
                             Fraction(anchor["left_nav_usd"])/Fraction(anchor["right_nav_usd"]))

    def test_selected_april_and_drawdown_snapshot(self):
        view=self.data["views"]["2020","B-M"]
        assert view["months"][3]["month"]==4
        april=view["months"][3]
        self.assertEqual((april["start"],april["end"]),("2020-03-31","2020-04-30"))
        self.assertEqual(format(april["diff_bp"],".6f"),"326.071107")
        self.assertEqual(format(april["leave_out_mean_bp"],".6f"),"-2.278102")
        dd=self.data["drawdowns"]["2020","B"]
        self.assertEqual((format(dd["daily_pct"],".3f"),format(dd["monthly_pct"],".3f")),
                         ("9.715","5.878"))
        self.assertEqual(dd["daily_trough"],"2020-03-23")

    def test_inconsistent_version_change_is_stop(self):
        bp = dict(self.raw["B-M",],version_change_bp="0")
        with self.assertRaises(Issue) as result:
            decompose(bp,self.data["annual"]["2020","B-M"])
        self.assertEqual(result.exception.status,"STOP")
        self.assertIn("Мост версий",str(result.exception))

    def test_inconsistent_last_day_and_date_are_rejected(self):
        raw = self.raw["B-M",]
        anchor = self.data["annual"]["2020","B-M"]
        for alternate in (dict(raw,archive_extra_day_bp="-47"),dict(raw,date=DEC31)):
            with self.subTest(alternate=alternate), self.assertRaises(Issue) as failed:
                decompose(alternate,anchor)
            self.assertEqual(failed.exception.status,"STOP")

    def test_missing_common_text_keeps_accepted_archive_and_bridge(self):
        with TemporaryDirectory() as work:
            folder=Path(work)
            copy_inputs(folder,absent=COMMON)
            result=calculate(folder)
        self.assertEqual(result["status"],"PARTIAL")
        self.assertIsNone(result["common"])
        self.assertEqual((len(result["annual"]),len(result["bridge"])),(9,3))
        self.assertTrue(all(row["status"]=="OK" for row in result["bridge"]))
        self.assertIn("Ставка общей программы или архива остается UNKNOWN",
                      defense(result,list(bridge_output(result))))

    def test_bad_bridge_hash_does_not_remove_monthly_views(self):
        with TemporaryDirectory() as work:
            folder=Path(work)
            copy_inputs(folder,changed=BRIDGE)
            result=calculate(folder)
        self.assertEqual(result["status"],"STOP")
        self.assertEqual(result["bridge"],[])
        self.assertEqual(len(result["views"]),9)
        self.assertTrue(any(row["key"]==BRIDGE for row in result["issues"]))

    def test_payload_does_not_mutate_typed_inputs(self):
        held=self.data["drawdowns"]["2020","B"]["daily_pct"]
        self.assertIsInstance(held,Fraction)
        html_payload(self.data,list(self.rows.values()))
        self.assertEqual(self.data["drawdowns"]["2020","B"]["daily_pct"],held)
        self.assertIsInstance(self.data["drawdowns"]["2020","B"]["daily_pct"],Fraction)


class TestDelivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=TemporaryDirectory()
        cls.folder=Path(cls.temp.name)/"output"
        run(ROOT,cls.folder)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_claim_keys_units_and_available_evidence(self):
        with (self.folder/"claims.csv").open(newline="",encoding="utf-8") as file:
            csv_reader=csv.DictReader(file)
            self.assertEqual(csv_reader.fieldnames,list(CLAIMS))
            rows=list(csv_reader)
        self.assertEqual(len(rows),len({r["id"] for r in rows}))
        self.assertTrue(all(r["id"].startswith("sol_2_") and r["limit"] and r["source_key"] for r in rows))
        for row in rows:
            self.assertRegex(row["value"],r"^(?:-?\d+(?:\.\d+)?|UNKNOWN)$")
            source=row["source_path"]
            path = self.folder/"bridge.csv" if source==f"{ROLE}/output/bridge.csv" else ROOT/source
            self.assertTrue(path.is_file(),source)
        self.assertEqual(next(r for r in rows if r["id"]=="sol_2_2020_B-M_last_day_usd")["value"],"-540.560000000")

    def test_demo_payload_and_autonomous_assets(self):
        page=(self.folder/"demo.html").read_text(encoding="utf-8")
        self.assertNotIn("__R96_PAYLOAD__",page)
        self.assertNotRegex(page,r'<(?:link|script)[^>]+(?:src|href)=')
        self.assertIn("connect-src 'none'",page)
        payload=json.loads(re.search(r'<script type="application/json" id="payload">(.*?)</script>',page,re.S).group(1))
        self.assertEqual(len(payload["annual"]),9)
        self.assertEqual(sum(len(v["months"]) for v in payload["views"].values()),108)
        self.assertEqual(len(payload["drawdowns"]),9)
        self.assertEqual(payload["bridges"]["B-M"]["common_30_usd"],"4088.865711")

    def test_manuscript_and_defense_use_the_same_dates_and_claims(self):
        chapter=(self.folder/"manuscript.md").read_text(encoding="utf-8")
        oral=(self.folder/"defense.md").read_text(encoding="utf-8")
        self.assertIn("?",chapter.splitlines()[0])
        self.assertNotRegex(chapter,r"\bR\d+\b")
        for token in ("30 декабря","31 декабря","540,56","301,01","350,15"):
            self.assertIn(token,chapter)
        self.assertIn("540,56",oral)
        self.assertIn("3 б.п. на сторону",oral)
        self.assertIn("demo.html",oral)

    def test_summary_has_status_findings_limits_and_test_count(self):
        book=json.loads((self.folder/"summary.json").read_text(encoding="utf-8"))
        self.assertEqual((book["role"],book["status"]),("sol_2","OK"))
        self.assertTrue(book["limits"])
        self.assertEqual(book["findings"]["monthly_pairs"],108)
        count=sum(len(unittest.defaultTestLoader.getTestCaseNames(cls)) for cls in (TestDelivery,TestEvidence))
        self.assertEqual((count,book["author_tests"]),(AUTHOR_TESTS,AUTHOR_TESTS))
