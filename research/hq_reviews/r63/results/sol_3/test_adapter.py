"""Авторские проверки общего среза и отдельного искусственного года"""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from run import END, cash, nav_counterexample, pins

ROOT = cash.ROOT
FIXED = ROOT / "research/hq_reviews/r63/fixed"
START = cash.panel.START
HORIZON = cash.panel.END
STARTING = {"H": 90_039_000, "B": 100_030_000, "M": 95_029_000}


def table(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def put(folder, name, rows):
    with (folder / f"{name}.csv").open("w", encoding="utf-8", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=cash.panel.SCHEMAS[name].split(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def change(folder, name, alter):
    put(folder, name, alter(table(folder / f"{name}.csv")))


def synthetic(folder):
    """Продажа и выплата по вымышленным акциям пересекают две соседние проверки"""
    days, _, _ = cash.panel.calendar(ROOT, HORIZON)
    tables = {name: [] for name in cash.panel.SCHEMAS}
    entitlements = [
        ("SYNTH_SOLD", "2020-01-02", "2020-01-30", 15_000_000),
        ("SYNTH_HELD", "2020-01-06", "2020-02-03", 7_000_000),
    ]
    for model in cash.MODELS:
        free, pending, positions = STARTING[model], 0, {"SYNTH_SOLD": (3, 1000), "SYNTH_HELD": (1, 1000)}
        for day in days:
            buy = sell = fee = earned = 0
            if day == "2020-01-02":
                tables["orders"].append(dict(model=model, signal=START, date=day, security_id="SYNTH_SOLD", order=-3,
                                             limit_cents=1000, close_cents=1000, fill=-3, fee_micro=9000))
                sell, fee = 30_000_000, 9000
                pending += sell - fee
                del positions["SYNTH_SOLD"]
            if day == "2020-01-07":
                free += pending
                pending = 0
            if day == "2020-02-03":
                tables["orders"].append(dict(model=model, signal="2020-01-31", date=day, security_id="SYNTH_BOUGHT", order=100,
                                             limit_cents=100, close_cents=99, fill=100, fee_micro=29700))
                buy, fee = 99_000_000, 29_700
                free -= buy + fee
                positions["SYNTH_BOUGHT"] = (100, 99)
            for sid, origin, pay, amount in entitlements:
                if day == origin:
                    earned += amount
                    tables["events"].append(dict(model=model, date=day, security_id=sid, origin=origin,
                                                 action="EARN", amount_micro=amount))
                if day == pay:
                    free += amount
                    tables["events"].append(dict(model=model, date=day, security_id=sid, origin=origin,
                                                 action="PAY_AFTER_TRADE", amount_micro=amount))
            equity = sum(q * cents * cash.CENT for q, cents in positions.values())
            rights = sum(amount for _, origin, pay, amount in entitlements if origin <= day < pay)
            for sid, (q, cents) in positions.items():
                tables["positions"].append(dict(model=model, date=day, security_id=sid, shares=q, cents=cents))
            tables["daily"].append(dict(model=model, date=day, cash=free, rights=rights, pending=pending, equity=equity,
                                       nav=free + pending + rights + equity, price=0, earned=earned, fee=fee, buy=buy, sell=sell))
    for name, rows in tables.items():
        put(folder, name, rows)


class PinnedPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cash.analyze(FIXED, END)
        cls.rows = cls.result["rows"]

    def test_pins_counts_missing_fifth_package_and_json_interface(self):
        self.assertEqual(len(pins(ROOT)), 64)
        self.assertEqual((self.result["status"], self.result["end"], self.result["issues"]), ("OK", END, []))
        q = self.result["summary"]
        self.assertEqual((q["valuation_rows"], q["transitions_per_book"], q["submitted_orders"], q["book_decisions"],
                          q["sales"], q["rights_rows"]), (252, 83, 142, 12, 41, 171))
        self.assertEqual(q["signals_without_execution_in_prefix"], [END])
        self.assertEqual(len(json.loads(json.dumps(self.result))["rows"]["unknown_rights"]), 6)
        self.assertEqual(q["actual_spendability"], "UNKNOWN")

    def test_sale_dates_and_pending_independent_of_cash_postings(self):
        observed = {(row["model"], row["date"]): row for row in table(FIXED / "daily.csv")}
        for row in self.rows["daily_cash_check"]:
            model, day = row["model"], row["date"]
            queue = sum(s["receivable_micro"] for s in self.rows["sales"]
                        if s["model"] == model and s["sale_date"] <= day < s["first_model_open"])
            self.assertEqual(queue, int(observed[model, day]["pending"]))
            self.assertEqual(row["cash_and_pending_check_micro"], queue + int(observed[model, day]["cash"]))
        h = [r for r in self.rows["sales"] if (r["model"], r["sale_date"]) == ("H", "2020-02-03")]
        self.assertEqual((len(h), sum(r["receivable_micro"] for r in h)), (4, 39_078_832_832))
        self.assertEqual({(r["settlement_t_plus_2"], r["first_model_open"]) for r in h}, {("2020-02-05", "2020-02-06")})

    def test_packages_reserve_price_slack_and_intraday_separation(self):
        for row in self.rows["packages"]:
            self.assertGreaterEqual(row["reserve_slack_micro"], 0)
            self.assertEqual(row["reserve_micro"], row["buy_debit_micro"] + row["unused_reserve_micro"])
            self.assertEqual(row["unused_reserve_micro"], row["unfilled_buy_reserve_micro"] + row["filled_price_saving_micro"])
            self.assertEqual(row["cash_at_close_micro"], row["execution_slack_micro"] + row["div_pay_after_trade_micro"])
            self.assertEqual(row["cash_before_buy_micro"], row["cash_micro"] + row["sale_release_open_micro"])

    def test_frontiers_for_each_book_and_joint(self):
        for scope in (*cash.MODELS, "ALL"):
            for phase, maximum in (("RESERVE", 15), ("EXECUTION", 16), ("BOTH", 15)):
                actual = [r for r in self.rows["frontier"] if (r["scope"], r["stage"]) == (scope, phase)]
                self.assertEqual([(r["sale_lag_from"], r["sale_lag_to"], r["max_div_lag_sessions"], r["full_div_hold_funded"])
                                  for r in actual], [(0, maximum, 83, True), (maximum + 1, 83, -1, False),
                                                    (cash.HOLD, cash.HOLD, -1, False)])
        row = next(r for r in self.rows["full_hold"] if
                   (r["scope"], r["stage"], r["sale_lag"], r["div_lag"]) == ("ALL", "BOTH", 0, cash.HOLD))
        self.assertEqual((row["status"], row["min_margin_micro"]), ("FUNDED", 213_181_924))

    def test_first_witness_sums_includes_sales_and_payouts(self):
        witnesses = {(r["model"], r["phase"], r["sale_lag"], r["div_lag"]): r for r in self.rows["witness"]}
        reserve = witnesses["H", "RESERVE", 16, 16]
        self.assertEqual((reserve["date"], reserve["margin_micro"], reserve["sale_loss_micro"], reserve["div_loss_micro"]),
                         ("2020-02-28", -38_713_131_210, 39_078_832_832, 71_920_000))
        exec16, exec17 = witnesses["H", "EXECUTION", 16, 16], witnesses["H", "EXECUTION", 17, 17]
        self.assertEqual((exec16["date"], exec16["margin_micro"], exec16["path_state"]),
                         ("2020-03-02", 30_526_527_156, "DIAGNOSTIC_AFTER_DEFICIT"))
        self.assertEqual((exec17["sale_loss_micro"], exec17["margin_micro"]), (39_078_832_832, -8_552_305_676))
        for key, witness in witnesses.items():
            lost = [r for r in self.rows["witness_receipts"]
                    if (r["model"], r["phase"], r["sale_lag"], r["div_lag"]) == key and r["phase_date"] == witness["date"]]
            self.assertEqual(sum(r["amount_micro"] for r in lost), witness["sale_loss_micro"] + witness["div_loss_micro"])
        sales16 = [r for r in self.rows["witness_receipts"] if
                   (r["model"], r["phase"], r["sale_lag"], r["div_lag"], r["kind"]) == ("H", "RESERVE", 16, 16, "SALE")]
        self.assertEqual({r["shifted_receipt_date"] for r in sales16}, {"2020-03-02"})

    def test_nav_counterexample_has_two_distinct_margin_deficits(self):
        c = nav_counterexample()
        self.assertEqual((c["scope"], c["nav_micro"], c["reserve_margin_micro"], c["execution_margin_micro"]),
                         ("SYNTHETIC_ONLY", 100_000_000_000, -3_751_575_000, -3_501_500_000))


class SyntheticPrefix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        synthetic(self.folder)

    def test_full_artificial_year_and_joint_cascade(self):
        r = cash.analyze(self.folder, HORIZON)
        self.assertEqual((r["status"], r["end"], r["summary"]["valuation_rows"], r["summary"]["book_decisions"]),
                         ("OK", HORIZON, 759, 36))
        rows = [s for s in r["rows"]["frontier"] if s["scope"] == "H" and s["stage"] == "BOTH"]
        days, _, _ = cash.panel.calendar(ROOT, HORIZON)
        sale_cross = days.index("2020-01-31") - days.index("2020-01-07") + 1
        for line in rows:
            finite = isinstance(line["sale_lag_from"], int)
            expected = 1 if not finite or line["sale_lag_from"] >= sale_cross else 252
            self.assertEqual(line["max_div_lag_sessions"], expected)
            self.assertEqual(line["full_div_hold_funded"], expected == 252)
        self.assertEqual([(line["sale_lag_from"], line["sale_lag_to"]) for line in rows],
                         [(0, sale_cross - 1), (sale_cross, 252), (cash.HOLD, cash.HOLD)])
        b = next(line for line in r["rows"]["full_hold"] if
                 (line["scope"], line["stage"], line["sale_lag"], line["div_lag"]) == ("B", "BOTH", cash.HOLD, cash.HOLD))
        self.assertEqual((b["status"], b["min_margin_micro"]), ("FUNDED", 0))
        self.assertEqual(r["summary"]["stress"]["joint_first_equal"], {"RESERVE": sale_cross, "EXECUTION": sale_cross + 1, "BOTH": sale_cross})

    def test_same_close_dividend_is_excluded_at_trade_but_credited_after(self):
        r = cash.analyze(self.folder, "2020-02-03")
        rows = r["rows"]["packages"]
        h = next(p for p in rows if (p["model"], p["signal"]) == ("H", "2020-01-31"))
        self.assertEqual((h["cash_before_buy_micro"], h["div_pay_after_trade_micro"], h["cash_at_close_micro"]),
                         (135_030_000, 7_000_000, 43_000_300))
        late = [p for p in r["rows"]["witness_receipts"] if p["phase"] == "EXECUTION" and p["kind"] == "DIVIDEND"]
        self.assertTrue(late)
        self.assertEqual({p["receipt_date"] for p in late}, {"2020-01-30"})

    def test_cannot_move_pending_to_cash_before_authorized_open(self):
        def premature(rows):
            return [dict(r, cash=int(r["cash"]) + int(r["pending"]), pending=0)
                    if (r["model"], r["date"]) == ("H", "2020-01-06") else r for r in rows]

        change(self.folder, "daily", premature)
        r = cash.analyze(self.folder, "2020-01-10")
        self.assertEqual((r["status"], r["end"], r["issues"]), ("STOP", "2020-01-03",
                         [{"key": "H/2020-01-06/pending", "reason": "SETTLEMENT_QUEUE_MISMATCH"}]))

    def test_missing_and_conflicting_settlement_are_distinct(self):
        schedule = cash.read_settlements("2020-01-10")
        broken = {**schedule, "2020-01-02": dict(schedule["2020-01-02"], first_open_strictly_after="2020-01-06")}
        for mapping, status, reason in (({}, "UNKNOWN", "MISSING_SETTLEMENT_ROW"),
                                        (broken, "STOP", "CONFLICTING_FIRST_OPEN_STRICTLY_AFTER")):
            with self.subTest(status=status), patch.object(cash, "read_settlements", return_value=mapping):
                r = cash.analyze(self.folder, "2020-01-10")
                self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), (status, START, reason))

    def test_missing_book_and_invalid_future_payload_respect_prefix(self):
        end = "2020-01-31"
        baseline = cash.analyze(self.folder, end)
        self.assertEqual((baseline["status"], baseline["summary"]["book_decisions"],
                          baseline["summary"]["signals_without_execution_in_prefix"]), ("OK", 3, [end]))
        change(self.folder, "orders", lambda rows: [dict(r, limit_cents="UNKNOWN") if r["date"] > end else r for r in rows])
        self.assertEqual(cash.analyze(self.folder, end), baseline)
        synthetic(self.folder)
        change(self.folder, "daily", lambda rows: [r for r in rows if (r["model"], r["date"]) != ("B", "2020-02-04")])
        r = cash.analyze(self.folder, "2020-02-05")
        self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), ("UNKNOWN", "2020-02-03", "MISSING_BOOK_DATE"))

    def test_initial_and_last_authorized_dates(self):
        r = cash.analyze(self.folder, START)
        self.assertEqual((r["status"], r["summary"]["stress"]["status"], r["rows"]["frontier"]),
                         ("OK", "NO_COMPLETE_PACKAGES", []))
        weekend = cash.analyze(self.folder, "2020-04-04")
        self.assertEqual((weekend["status"], weekend["end"]), ("UNKNOWN", "2020-04-03"))
        schedule = cash.read_settlements(HORIZON)
        _, _, next_open = cash.panel.calendar(ROOT, HORIZON)
        self.assertEqual(cash.sale_schedule("2020-12-28", "last", schedule, next_open), (HORIZON, "OUTSIDE_CALENDAR"))
        self.assertEqual(cash.sale_schedule(HORIZON, "last", schedule, next_open), ("OUTSIDE_CALENDAR", "OUTSIDE_CALENDAR"))


if __name__ == "__main__":
    unittest.main()
