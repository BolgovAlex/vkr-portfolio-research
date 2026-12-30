from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import account
from run import TASK, write_result
from study import calculate


ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / TASK / "shared"
START = "2018-12-31"
BUY = "2019-01-02"
SALE = "2019-01-03"
TRANSFER = "2019-01-04"


def date_key(day, year="2019", model="H"):
    return dict(year=year, model=model, date=day)


def balance(day, cash, pending="0", rights="0"):
    return dict(date_key(day), settled_cash_usd=cash, unsettled_sales_usd=pending, dividend_receivables_usd=rights)


def execution(day, qty, price, fee="0.03"):
    return dict(date_key(day), issue="81", qty=str(qty), price=price, fee=fee)


def valuation(day, stocks):
    return dict(date_key(day), stocks=stocks)


def sample():
    calendar = [date_key(d) for d in (START, BUY, SALE, TRANSFER)]
    amounts = [balance(START, "100000"), balance(BUY, "99799.94"), balance(SALE, "99799.94", "99.97", "3"),
               balance(TRANSFER, "99899.91", "0", "3")]
    fills = [execution(BUY, 10, "20", "0.06"), execution(SALE, -4, "25", "0.03")]
    prices = [valuation(START, 0), valuation(BUY, Fraction(200)), valuation(SALE, 150), valuation(TRANSFER, "150")]
    return calendar, amounts, fills, prices


class AccountTests(unittest.TestCase):
    def test_exact_costs_residual_and_settlement_move(self):
        start, buy, sale, transfer = account(*sample())
        self.assertEqual((start["nav"], start["trade_net"], start["other"]), (100_000, 0, 0))
        self.assertIsInstance(start["nav"], Fraction)
        self.assertEqual((buy["buy_gross"], buy["fees"], buy["trade_net"], buy["other"]),
                         (200, Fraction("0.06"), Fraction("-200.06"), 0))
        self.assertEqual((sale["sale_gross"], sale["trade_net"], sale["delta_rights"], sale["other"]),
                         (100, Fraction("99.97"), 3, 3))
        self.assertEqual((sale["cash_overstatement"], sale["money_total"] - sale["cash"]), (Fraction("102.97"),) * 2)
        self.assertEqual((transfer["delta_cash"], transfer["delta_pending"], transfer["other"]),
                         (Fraction("99.97"), Fraction("-99.97"), 0))
        self.assertEqual((transfer["nav"], transfer["bridge_error"]), (sale["nav"], 0))

    def test_absence_of_stock_value_only_limits_dependent_nav(self):
        calendar, money, fills, valuations = sample()
        valuations[1] = dict(valuations[1], stocks=None, values={"81": None})
        states = account(calendar, money, fills, valuations)
        self.assertEqual((states[1]["stocks"], states[1]["nav"], states[1]["nav_status"]), (None, None, "UNKNOWN"))
        self.assertEqual((states[1]["cash"], states[1]["trade_net"], states[1]["other"]),
                         (Fraction("99799.94"), Fraction("-200.06"), 0))
        self.assertEqual((states[2]["stocks"], states[2]["nav_status"]), (150, "READY"))

    def test_missing_account_day_is_local_and_no_reanchoring(self):
        calendar, money, fills, valuations = sample()
        states = account(calendar, [money[0], *money[2:]], fills, valuations)
        missing, resumed, later = states[1:]
        self.assertEqual((missing["cash"], missing["pending"], missing["rights"], missing["nav"]), (None,) * 4)
        self.assertEqual(missing["trade_net"], Fraction("-200.06"))
        self.assertIsNotNone(resumed["nav"])
        self.assertIsNone(resumed["other"])
        self.assertEqual((later["delta_cash"], later["other"]), (Fraction("99.97"), 0))
        self.assertIsNone(later["cumulative_other"])

    def test_unknown_execution_fee_does_not_consume_observed_cash(self):
        calendar, money, fills, valuations = sample()
        fills[0] = dict(fills[0], fee="UNKNOWN")
        states = account(calendar, money, fills, valuations)
        self.assertEqual((states[1]["buy_gross"], states[1]["fees"], states[1]["trade_net"], states[1]["other"]),
                         (200, None, None, None))
        self.assertEqual(states[1]["nav"], Fraction("99999.94"))
        self.assertEqual(states[2]["other"], 3)
        self.assertIsNone(states[2]["cumulative_trade_net"])

    def test_closed_initial_policy_without_account_or_value_observation(self):
        self.assertEqual(account([date_key(START)], [], [], [])[0]["nav"], 100000)
        with self.assertRaisesRegex(ValueError, "accounts.*начальной"):
            account([date_key(START)], [balance(START, "99999")], [], [])
        with self.assertRaisesRegex(ValueError, "valuations.*начальный"):
            account([date_key(START)], [], [], [valuation(START, 1)])

    def test_input_order_does_not_create_new_observations(self):
        parts = sample()
        original = deepcopy(parts)
        states = account(*(list(reversed(tape)) for tape in parts))
        self.assertEqual(states, account(*parts))
        self.assertEqual(parts, original)

    def test_missing_optional_price_rows_and_structural_inputs_are_distinct(self):
        calendar, money, fills, valuations = sample()
        self.assertIsNone(account(calendar, money, fills, valuations[:1])[1]["nav"])
        failures = [
            (calendar, [*money, money[0]], fills, valuations, "accounts.*дубликат"),
            (calendar, money, [*fills, fills[0]], valuations, "fills.*дубликат"),
            (calendar, money, fills, [*valuations, valuations[0]], "valuations.*дубликат"),
            (calendar, money, [dict(fills[0], qty="0")], valuations, "fills.*ненулевого"),
            (calendar, money, [dict(fills[0], fee="-1")], valuations, "fills.*неотрицательной"),
            (calendar, money, [dict(fills[0], price=20.0)], valuations, "fills.*недопустимое"),
            (calendar, money, fills, [dict(valuations[0], year="2020")], "valuations.*вне"),
        ]
        for c, m, f, v, reason in failures:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                account(c, m, f, v)
        with self.assertRaisesRegex(ValueError, "accounts.*dividend_receivables_usd"):
            partial = {field: value for field, value in money[1].items() if field != "dividend_receivables_usd"}
            account(calendar, [partial], fills, valuations)

    def test_future_fill_and_mixed_calendars_are_rejected(self):
        calendar, money, fills, valuations = sample()
        with self.assertRaisesRegex(ValueError, "fills.*вне"):
            account(calendar[:2], money[:2], fills, valuations[:2])
        with self.assertRaisesRegex(ValueError, "calendar.*одна пара"):
            account([*calendar, date_key("2019-12-31", year="2020")], money, fills, valuations)


class PublishedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.summary = calculate(SHARED)

    def test_all_nine_books_and_account_anchors(self):
        self.assertEqual((self.summary["dates"], self.summary["fills"]), (2280, 1387))
        self.assertEqual(self.summary["nav_control"], {"MATCH": 2280})
        self.assertEqual(self.summary["bridge_check"], {"MATCH": 2280})
        self.assertEqual(self.summary["transitions"], {"WITH_SALE": 99, "WITHOUT_FILL": 545})
        self.assertEqual(self.summary["nonzero_other"], 303)
        closed_2019, started_2020 = [
            next(row for row in self.result["daily"] if (row["year"], row["model"], row["date"]) == (y, "H", "2019-12-31"))
            for y in ("2019", "2020")
        ]
        self.assertNotEqual(closed_2019["nav"], 100000)
        self.assertEqual((started_2020["cash"], started_2020["nav"], started_2020["other"]), (100000, 100000, 0))

    def test_first_packages_and_largest_h_residual(self):
        h_first = [row for row in self.result["examples"] if row["example"] == "H_FIRST_PACKAGE"]
        self.assertEqual([row["cash"] for row in h_first], [Fraction("21518.002462"), Fraction("21115.811841")])
        self.assertEqual([row["fees"] for row in h_first], [Fraction("23.537538"), Fraction("23.658159")])
        self.assertTrue(all(row["other"] == 0 for row in h_first))
        h = self.summary["largest_other_h"]
        self.assertEqual((h["year"], h["date"], h["other"], h["trade_net"]),
                         ("2020", "2020-12-14", Fraction("219.58"), 0))
        self.assertEqual((h["delta_cash"], h["delta_pending"], h["delta_rights"]),
                         (Fraction("6.25"), 0, Fraction("213.33")))

    def test_cash_mixing_and_the_observed_reclassification_after_sales(self):
        gaps = [row for row in self.result["examples"] if row["example"] == "YEAR_CASH_OVERSTATEMENT"]
        self.assertEqual([row["cash_overstatement"] for row in gaps],
                         list(map(Fraction, ("64457.772886", "66947.019172", "61388.165039"))))
        row = next(row for row in self.result["transitions"]
                   if (row["year"], row["model"], row["date"]) == ("2020", "B", "2020-12-04"))
        self.assertEqual((row["fill_count"], row["other"], row["transition"]), (0, 0, "WITHOUT_FILL"))
        self.assertEqual((row["delta_cash"], row["delta_pending"]), (Fraction("66782.719172"), Fraction("-66782.719172")))

    def test_gap_and_physical_prefixes(self):
        rows = self.result["valuation_gap"]
        self.assertEqual(rows[1]["masked_issue"], "81")
        self.assertIsNone(rows[1]["nav"])
        self.assertEqual(rows[1]["cash"], Fraction("21518.002462"))
        self.assertEqual(rows[2]["nav"], Fraction("99807.652462"))
        self.assertEqual(self.summary["prefix"], {"MATCH": 6})
        self.assertTrue(all(row["withheld_fills"] > 0 for row in self.result["prefix_checks"]))

    def test_writer_keeps_unknown_and_stop_and_no_observed_prices_in_mask(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            write_result(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["restrictions"]["strict_R70_daily_holdings"], "UNKNOWN")
            self.assertEqual(summary["restrictions"]["new_trading"], "STOP")
            self.assertIn("ARTIFICIAL_VALUATION_GAP", (out / "valuation_gap.csv").read_text(encoding="utf-8"))
