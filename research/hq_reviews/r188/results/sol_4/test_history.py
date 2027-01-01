"""Авторские проверки глубины просадки, границы окна и денежных статей"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r188.results.sol_4.api import history, study


def point(day, months, nav, fees="0"):
    return dict(
        book="H", date=day, phase="STRICT" if months else "START", months=months,
        nav_usd=D(nav), cumulative_fees_usd=D(fees),
    )


def horizon(end, months, nav, **changes):
    return dict(
        dict(
            book="H", scope="STRICT", start="2017-12-29", end=end, months=months,
            nav_usd=D(nav), fees_usd=D(0), buy_usd=D(0), sell_usd=D(0), exit_usd=D(0),
            max_drawdown=D(0), drawdown_peak=None, drawdown_trough=None,
        ),
        **changes,
    )


class UnreadableFuture:
    def __getitem__(self, _):
        raise AssertionError("Опорная точка после конца окна была прочитана")


class HistoryTests(unittest.TestCase):
    def test_strict_prefix_keeps_last_peak_and_first_trough(self):
        points = [
            point("2017-12-29", 0, "100"),
            point("2018-01-31", 1, "150"),
            point("2018-02-28", 2, "150"),
            point("2018-03-29", 3, "120"),
            point("2018-04-30", 4, "120"),
            point("2018-05-31", 5, "130", fees="0.012"),
            UnreadableFuture(),
        ]
        end = horizon(
            "2018-05-31", 5, "130",
            fees_usd=D("0.012"), buy_usd=D(25), sell_usd=D(15), exit_usd=D(7),
            max_drawdown=D("0.28"), drawdown_peak="2018-02-28", drawdown_trough="2018-03-01",
        )
        with localcontext() as ctx:
            ctx.prec = 4
            result = history(points, end)
        self.assertEqual((result["status"], result["checkpoints"]), ("OK", 6))
        self.assertEqual(result["checkpoint_drawdown_pct"], "20.00000000")
        self.assertEqual(result["drawdown_gap_pp"], "8.00000000")
        self.assertEqual(result["checkpoint_peak"], "2018-02-28")
        self.assertEqual(result["checkpoint_trough"], "2018-03-29")
        self.assertEqual((result["peak"], result["trough"]), ("2018-02-28", "2018-03-01"))
        self.assertEqual(result["gross_usd"], "40.00000000")
        self.assertEqual(result["fee_per_gross_bp"], "3.00000000")
        self.assertEqual(D(result["exit_share_pct"]).quantize(D("0.00000001")), D("46.66666667"))

    def test_missing_endpoint_makes_sampled_drawdown_unknown(self):
        for last in (
            point("2018-02-28", 2, "150"),
            {**point("2018-01-31", 1, "100"), "nav_usd": None},
        ):
            points = [point("2017-12-29", 0, "100"), last]
            result = history(points, horizon("2018-01-31", 1, "100"))
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertIsNone(result["checkpoint_drawdown_pct"])
            self.assertIsNone(result["drawdown_gap_pp"])
            self.assertEqual(result["end_nav_usd"], "100.00000000")

    def test_no_sales_has_no_denominator(self):
        points = [point("2017-12-29", 0, "100"), point("2018-01-31", 1, "110")]
        result = history(points, horizon("2018-01-31", 1, "110"))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["checkpoint_drawdown_pct"], "0.00000000")
        self.assertIsNone(result["checkpoint_peak"])
        self.assertIsNone(result["exit_share_pct"])
        self.assertIsNone(result["fee_per_gross_bp"])

    def test_fee_mismatch_stops(self):
        points = [point("2017-12-29", 0, "100"), point("2018-01-31", 1, "110", fees="0.01")]
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            history(points, horizon("2018-01-31", 1, "110"))

    def test_saved_panel(self):
        result = study()
        self.assertEqual(result["status"], "OK")
        e = result["strict_270"]["E"]
        self.assertEqual((e["checkpoints"], result["flat_300"]["E"]["checkpoints"]), (24, 27))
        self.assertEqual((e["peak"], e["trough"]), ("1998-03-31", "2009-02-27"))
        self.assertEqual((e["checkpoint_peak"], e["checkpoint_trough"]), ("2006-12-29", "2008-12-31"))
        self.assertEqual(D(e["drawdown_gap_pp"]).quantize(D("0.0001")), D("10.7819"))
        self.assertEqual(e["drawdown_gap_pp"], result["flat_300"]["E"]["drawdown_gap_pp"])
        self.assertEqual(D(e["exit_share_pct"]).quantize(D("0.01")), D("96.81"))
        for pair, change_usd, change_bp in zip(
            result["pair_differences"], ("14477.18487111225", "-51100.91651510693"),
            ("185.5980", "-357.5547"), strict=True,
        ):
            change = pair["continuation_30"]
            self.assertEqual(D(change["nav_diff_change_usd"]), D(change_usd))
            self.assertEqual(D(change["log_diff_change_bp"]).quantize(D("0.0001")), D(change_bp))
            self.assertEqual(
                D(pair["flat_300"]["nav_diff_usd"]) - D(pair["strict_270"]["nav_diff_usd"]), D(change_usd)
            )


if __name__ == "__main__":
    unittest.main()
