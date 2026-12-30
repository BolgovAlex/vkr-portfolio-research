from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import START_CASH, account
from run import TASK, calculate, snapshot
from study import DOCUMENTED, RECORDED, load_income, replay, slice_rows, write_input


ROOT = Path(__file__).resolve().parents[5]
FIRST = "2019-12-31"
BUY_DAY = "2020-01-02"
SALE_DAY = "2020-01-03"
RELEASE_DAY = "2020-01-06"


def sessions(*days):
    return [dict(model="H", date=day) for day in days]


def income_row(day, *, earned=0, paid=0, rights=0, cash_unknown=False, rights_unknown=False):
    return dict(model="H", date=day, known_earned_micro=earned, known_paid_micro=paid,
                known_rights_micro=rights, cash_unknown=cash_unknown, rights_unknown=rights_unknown)


def quote(day, cents=1000, issue="22"):
    return dict(model="H", date=day, issue=issue, close_cents=str(cents))


def move(day, filled, *, buy=0, sale=0, fee=0, release="", issue="22"):
    return dict(model="H", date=day, issue=issue, filled=str(filled), buy_micro=str(buy),
                sale_micro=str(sale), fee_micro=str(fee), release=release)


def sample():
    days = (FIRST, BUY_DAY, SALE_DAY, RELEASE_DAY)
    moves = [move(BUY_DAY, 10, buy=100_030_000, fee=30_000),
             move(SALE_DAY, -4, sale=47_985_600, fee=14_400, release=RELEASE_DAY)]
    marks = [quote(BUY_DAY), quote(SALE_DAY, 1200), quote(RELEASE_DAY, 1200)]
    flows = [income_row(FIRST), income_row(BUY_DAY, earned=7_000_000, rights=7_000_000),
             income_row(SALE_DAY, paid=7_000_000), income_row(RELEASE_DAY)]
    return sessions(*days), moves, marks, flows


class FunctionTests(unittest.TestCase):
    def test_purchase_fee_sale_pending_and_release_are_applied_once(self):
        before, buy, sale, release = account(*sample())
        self.assertEqual((before["known_cash_micro"], before["positions"], before["nav_micro"]),
                         (START_CASH, {}, START_CASH))
        self.assertEqual((buy["known_cash_micro"], buy["stock_micro"], buy["turnover_micro"], buy["cost_micro"]),
                         (START_CASH - 100_030_000, 100_000_000, 100_000_000, 30_000))
        self.assertEqual((sale["positions"], sale["prior_positions"]), ({"22": 6}, {"22": 10}))
        self.assertEqual(sale["pending_by_date"], {RELEASE_DAY: 47_985_600})
        self.assertEqual((sale["pending_micro"], sale["cost_micro"], sale["turnover_micro"], sale["price_micro"]),
                         (47_985_600, 14_400, 48_000_000, 20_000_000))
        self.assertEqual(sale["opening_known_cash_micro"], buy["known_cash_micro"])
        self.assertEqual(sale["known_cash_micro"], sale["opening_known_cash_micro"] + 7_000_000)
        self.assertEqual(release["released_micro"], 47_985_600)
        self.assertEqual(release["opening_known_cash_micro"], sale["known_cash_micro"] + 47_985_600)
        self.assertEqual((release["pending_micro"], release["pending_by_date"], release["nav_micro"]),
                         (0, {}, sale["nav_micro"]))

    def test_contract_uses_separate_unknowns_and_retains_known_movements(self):
        dates, moves, marks, _ = sample()
        flows = [income_row(FIRST), income_row(BUY_DAY, rights_unknown=True),
                 income_row(SALE_DAY, cash_unknown=True, paid=3_000_000),
                 income_row(RELEASE_DAY, paid=1_000_000)]
        _, buy, sale, release = account(dates, moves, marks, flows)
        self.assertEqual((buy["rights_unknown"], buy["cash_unknown"], buy["nav_micro"]), (True, False, None))
        self.assertEqual((sale["opening_cash_unknown"], sale["cash_unknown"], sale["rights_unknown"]),
                         (False, True, False))
        self.assertTrue(release["cash_unknown"])
        self.assertIsNone(release["nav_micro"])
        self.assertEqual(release["known_cash_micro"], sale["known_cash_micro"] + 47_985_600 + 1_000_000)
        self.assertEqual((release["stock_micro"], release["positions"]), (72_000_000, {"22": 6}))

    def test_a_missing_mark_limits_only_the_dependent_sums(self):
        dates, moves, marks, flows = sample()
        rows = account(dates, moves, [row for row in marks if row["date"] != SALE_DAY], flows)
        sale, release = rows[-2:]
        self.assertIsNone(sale["stock_micro"])
        self.assertIsNone(sale["price_micro"])
        self.assertIsNone(sale["nav_micro"])
        self.assertEqual(sale["unknown_mark_issues"], ["22"])
        self.assertEqual((sale["pending_micro"], sale["positions"]), (47_985_600, {"22": 6}))
        self.assertIsNone(release["price_micro"])
        self.assertIsNotNone(release["nav_micro"])

    def test_refusal_and_mark_do_not_enter_a_position(self):
        opening, following = account(sessions(FIRST, BUY_DAY), [move(BUY_DAY, 0)], [quote(BUY_DAY)],
                                     [income_row(FIRST), income_row(BUY_DAY)])
        self.assertEqual(following["positions"], {})
        self.assertEqual(following["nav_micro"], opening["nav_micro"])
        self.assertEqual((following["cost_micro"], following["turnover_micro"], following["pending_micro"]), (0, 0, 0))

    def test_full_exit_preserves_earlier_right_and_future_release_in_a_prefix(self):
        dates = sessions(FIRST, BUY_DAY, SALE_DAY)
        moves = [move(BUY_DAY, 10, buy=100_030_000, fee=30_000),
                 move(SALE_DAY, -10, sale=119_964_000, fee=36_000, release=RELEASE_DAY)]
        rows = account(dates, moves, [quote(BUY_DAY), quote(SALE_DAY, 1200)],
                       [income_row(FIRST), income_row(BUY_DAY, earned=7_000_000, rights=7_000_000),
                        income_row(SALE_DAY, rights=7_000_000)])
        self.assertEqual((rows[-1]["positions"], rows[-1]["known_rights_micro"]), ({}, 7_000_000))
        self.assertEqual(rows[-1]["pending_by_date"], {RELEASE_DAY: 119_964_000})
        self.assertEqual(rows[-1]["known_cash_micro"], rows[-2]["known_cash_micro"])

    def test_input_order_and_returned_snapshots_are_independent(self):
        args = sample()
        original = deepcopy(args)
        result = account(*(list(reversed(tape)) for tape in args))
        self.assertEqual(args, original)
        result[-1]["positions"]["22"] = 123
        self.assertEqual(result[1]["positions"], {"22": 10})
        self.assertEqual(result[2]["positions"], {"22": 6})
        self.assertEqual(result[2]["pending_by_date"], {RELEASE_DAY: 47_985_600})

    def test_conflicts_and_missing_mandatory_fields_name_the_input(self):
        dates, moves, marks, flows = sample()
        lots = [
            (dates, [*moves, moves[0]], marks, flows, "transfers.*дубликат"),
            (dates, moves, [*marks, marks[0]], flows, "marks.*дубликат"),
            (dates, moves, marks, flows[:-1], "flows.*пропущены"),
            (dates, moves, marks, [*flows, flows[0]], "flows.*дубликат"),
            (dates, [moves[0], dict(moves[1], filled="-11")], marks, flows, "transfers.*остатка"),
            (dates, [moves[0], dict(moves[1], release=SALE_DAY)], marks, flows, "transfers.*расчет"),
            (dates, [moves[0], dict(moves[1], release="2020-01-04")], marks, flows, "transfers.*расчет"),
            (dates, [moves[0], dict(moves[1], buy_micro="1")], marks, flows, "transfers.*продажи"),
            (dates, moves, marks, [dict(flows[0], cash_unknown="UNKNOWN"), *flows[1:]], "flows.*признак"),
        ]
        for c, t, m, f, reason in lots:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                account(c, t, m, f)
        with self.assertRaisesRegex(ValueError, "transfers.*fee_micro"):
            incomplete = {field: value for field, value in moves[0].items() if field != "fee_micro"}
            account(dates, [incomplete], marks, flows)

    def test_future_execution_and_missing_start_are_rejected(self):
        dates, moves, marks, flows = sample()
        with self.assertRaisesRegex(ValueError, "transfers.*вне"):
            account(dates[:2], moves, marks[:1], flows[:2])
        with self.assertRaisesRegex(ValueError, "calendar.*начинаться"):
            account(dates[1:], moves, marks, flows[1:])


class PublishedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.summary = calculate(ROOT)

    def test_all_recorded_control_components_and_the_nav_bridge(self):
        self.assertEqual(self.summary["states_by_version"], {DOCUMENTED: 759, RECORDED: 759})
        self.assertEqual(sum(r["match"] for r in self.summary["recorded_controls"]), 7575)
        self.assertEqual(sum(r["reference_unknown"] for r in self.summary["recorded_controls"]), 15)
        self.assertEqual(sum(r["mismatch"] for r in self.summary["recorded_controls"]), 0)
        self.assertEqual(self.summary["nav_bridge_mismatches"], 0)
        nav = next(row for row in self.summary["recorded_controls"] if row["field"] == "nav_micro")
        self.assertEqual(nav["match"], 759)

    def test_incoming_positions_and_zero_accruals_follow_built_lots(self):
        self.assertEqual(self.summary["lot_checks"], {"MATCH": 7862})
        self.assertEqual(self.summary["accrual_checks"], {DOCUMENTED: {"MATCH": 420}, RECORDED: {"MATCH": 420}})
        records = [row for row in self.result["accrual_checks"] if row["mode"] == DOCUMENTED]
        self.assertEqual(sum(row["incoming_shares"] == 0 for row in records), 311)
        t = {row["model"]: row["incoming_shares"] for row in records if
             (row["origin"], row["issue"]) == ("2020-10-08", "3")}
        self.assertEqual(t, {"H": 166, "B": 208, "M": 167})

    def test_unknowns_keep_determinable_positions_and_sales(self):
        facts = self.summary["comparison_by_model"]
        for model, gap in (("H", 86_320_000), ("B", 108_160_000), ("M", 86_840_000)):
            row = facts[model]
            self.assertEqual((row["first_rights_unknown"], row["first_cash_unknown"],
                              row["first_cash_difference"], row["cash_difference_at_first_micro"]),
                             ("2020-10-08", "2020-11-02", "2020-11-02", gap))
            self.assertEqual((row["same_holdings_dates"], row["same_pending_dates"]), (253, 253))
        sale, release = [next(row for row in self.result["daily"] if
                              (row["mode"], row["model"], row["date"]) == (DOCUMENTED, "B", date))
                         for date in ("2020-12-01", "2020-12-04")]
        self.assertEqual(sale["pending_by_date"], {"2020-12-04": 66_693_296_007})
        self.assertEqual(release["released_micro"], 66_693_296_007)
        self.assertIsNone(release["nav_micro"])

    def test_physical_documented_prefix_requires_no_entries_or_controls(self):
        source = ROOT / TASK / "shared"
        asof = "2020-10-30"
        with TemporaryDirectory() as work:
            target = Path(work)
            for name, field in (("calendar", "date"), ("transfers", "date"), ("marks", "date"),
                                ("accruals", "origin"), ("settlements", "date")):
                header, rows = slice_rows(source, name, "H", asof, field)
                write_input(target / f"{name}.csv", header, rows)
            (target / "patches.csv").write_bytes((source / "patches.csv").read_bytes())
            self.assertFalse(any((target / name).exists() for name in ("entries.csv", "controls.csv", "lot_controls.csv")))
            states, keys, moves = replay(target, "H", asof, DOCUMENTED, load_income())
        self.assertEqual(states[-1], snapshot(ROOT, "H", asof, DOCUMENTED)["state"])
        self.assertTrue(all(row["date"] < asof for row in moves))
        t = next(row for row in keys if row["case_id"] == "T|2020-10-08")
        self.assertIsNone(t["settlement_date"])
        self.assertEqual(t["status"], "OPEN_UNKNOWN_AMOUNT")
        self.assertEqual(self.summary["prefix_checks"], {"MATCH": 12})

    def test_date_output_uses_last_session_without_a_package(self):
        data = snapshot(ROOT, "H", "2020-11-01", DOCUMENTED)
        self.assertEqual((data["requested_asof"], data["state"]["date"]), ("2020-11-01", "2020-10-30"))
        self.assertIsNone(data["state"]["nav_micro"])
        self.assertEqual(data["state"]["known_cash_micro"], 62_301_839_742)
        self.assertEqual(data["unresolved_income"][0]["case_id"], "T|2020-10-08")
