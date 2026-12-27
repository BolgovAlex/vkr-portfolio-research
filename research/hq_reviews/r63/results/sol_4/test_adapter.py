import csv
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from adapter import FILES, MODELS, analyze, panel
from slippage import slippage_bounds


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
FIXED = REPO / "research/hq_reviews/r63/fixed"
END = "2020-04-30"


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


def write_rows(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=sorted(fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def synthetic_panel(folder, dates, with_position=False, unknown_right=False):
    data = {name: [] for name, _ in FILES}
    cash_start = 100_000_000_000
    for model in MODELS:
        for index, day in enumerate(dates):
            daily: dict[str, int | str] = {name: 0 for name in panel.DAILY_FIELDS - {"model", "date"}}
            daily.update({"model": model, "date": day, "cash": cash_start, "nav": cash_start})
            if model == "B" and index > 0 and with_position:
                equity, fee = 1_000_000_000, 300_000
                daily.update({"cash": cash_start - equity - fee, "nav": cash_start - fee, "equity": equity})
                data["positions"].append({"model": model, "date": day, "security_id": "SYNTHETIC.X",
                                          "shares": 10, "cents": 10_000})
                if index == 1:
                    daily.update({"buy": equity, "fee": fee})
                    data["orders"].append({
                        "model": model, "signal": dates[0], "date": day, "security_id": "SYNTHETIC.X",
                        "order": 10, "limit_cents": 10_001, "close_cents": 10_000, "fill": 10, "fee_micro": fee,
                    })
                if index == 2 and unknown_right:
                    data["events"].append({
                        "model": model, "date": day, "security_id": "SYNTHETIC.X", "origin": day,
                        "action": "NO_HOLDING_UNKNOWN_TERMS", "amount_micro": "UNKNOWN",
                    })
            data["daily"].append(daily)
    for name, fields in FILES:
        write_rows(folder / f"{name}.csv", fields, data[name])
    return data


class PortfolioInputTest(unittest.TestCase):
    def setUp(self):
        stack = TemporaryDirectory()
        self.addCleanup(stack.cleanup)
        self.folder = Path(stack.name)

    def test_pinned_input_reconciliation_limiting_price_and_depth(self):
        result = analyze(FIXED, END)
        self.assertEqual((result["status"], result["end"], result["issues"]), ("OK", END, []))
        self.assertEqual(result["summary"]["input_rows_confirmed"], {
            "daily": 252, "orders": 142, "positions": 2356, "events": 171,
        })
        self.assertEqual(result["summary"]["unknown_terms_without_holding"], 6)
        self.assertEqual(result["summary"]["recorded_filled_orders"], 122)
        self.assertEqual(result["summary"]["recorded_refusals"], 20)
        bounds = result["rows"]["limit_pair_thresholds.csv"]
        self.assertEqual({row["scope"]: row["inclusive_upper"] for row in bounds
                          if row["unit"] == "CENTS_PER_SHARE"}, {"B-H": 69, "H-M": 76, "B-M": 69, "ALL": 69})
        self.assertEqual({row["inclusive_upper"] for row in bounds if row["unit"] == "BASIS_POINTS"}, {"264000/4051"})
        self.assertEqual({row["first_failing_whole_step"] for row in bounds
                          if row["unit"] == "BASIS_POINTS"}, {66})
        witnesses = result["rows"]["limit_witnesses.csv"]
        for row in witnesses:
            deviation = (1 if row["fill"] > 0 else -1) * (Fraction(row["stressed_price_cents"]) - row["limit_cents"])
            if row["case"] == "ACTIVE_AT_INCLUSIVE_BOUNDARY":
                self.assertEqual(deviation, 0)
            else:
                self.assertGreater(deviation, 0)
        stress = result["summary"]["pair_stress"]["intervals"]
        self.assertFalse(any(row["can_reverse"] for row in stress if row["mode"] == "UNIFORM_PAIR"))
        local, = (row for row in stress if (row["pair"], row["unit"], row["mode"]) ==
                  ("H-M", "CENTS_PER_SHARE", "SHARED_KEYS_ALL_BOOKS_LOCAL"))
        self.assertEqual((local["min_gap_micro"], local["max_gap_micro"]), (-439_057_382, 673_657_912))
        self.assertEqual(result["summary"]["depth"]["minimum_common_depth"], 22)
        json.dumps(result, allow_nan=False)

    def test_missing_all_three_accounts_on_open_day_stops_before_it(self):
        missing = "2020-04-15"
        daily = read_rows(FIXED / "daily.csv")
        self.assertEqual(sum(row["date"] == missing for row in daily), 3)
        prior = analyze(FIXED, "2020-04-14")
        write_rows(self.folder / "daily.csv", daily[0].keys(), [row for row in daily if row["date"] != missing])
        for name in ("orders", "positions", "events"):
            copyfile(FIXED / f"{name}.csv", self.folder / f"{name}.csv")
        stopped = analyze(self.folder, END)
        self.assertEqual((stopped["status"], stopped["end"]), ("UNKNOWN", "2020-04-14"))
        self.assertEqual(stopped["issues"], [{"key": "daily/2020-04-15/B,H,M", "reason": "MISSING_COMMON_ACCOUNT"}])
        self.assertEqual(stopped["rows"], prior["rows"])

    def test_missing_held_position_and_unknown_right_report_dependent_key(self):
        dates = ["2019-12-31", "2020-01-02", "2020-01-03"]
        data = synthetic_panel(self.folder, dates, with_position=True, unknown_right=True)
        result = analyze(self.folder, dates[-1])
        self.assertEqual((result["status"], result["end"]), ("UNKNOWN", dates[1]))
        self.assertEqual(result["issues"], [{
            "key": "events/2020-01-03/B/SYNTHETIC.X/2020-01-03/NO_HOLDING_UNKNOWN_TERMS",
            "reason": "UNKNOWN_TERMS_WITH_HOLDING",
        }])

        fields = dict(FILES)["positions"]
        write_rows(self.folder / "positions.csv", fields, data["positions"][:1])
        result = analyze(self.folder, dates[-1])
        self.assertEqual((result["status"], result["end"]), ("UNKNOWN", dates[1]))
        self.assertEqual(result["issues"], [{"key": "positions/2020-01-03/B/SYNTHETIC.X",
                                              "reason": "MISSING_HELD_POSITION"}])

    def test_future_nonsession_excluded_and_end_is_trading_date(self):
        dates = ["2019-12-31", "2020-01-02", "2020-01-03", "2020-01-06"]
        data = synthetic_panel(self.folder, dates)
        data["daily"].append({**data["daily"][0], "date": "2020-01-04"})
        write_rows(self.folder / "daily.csv", panel.DAILY_FIELDS, data["daily"])
        prefix = analyze(self.folder, dates[2])
        self.assertEqual((prefix["status"], prefix["end"]), ("OK", dates[2]))
        invalid_end = analyze(self.folder, "2020-01-04")
        self.assertEqual(invalid_end["issues"], [{"key": "calendar/2020-01-04", "reason": "END_NOT_TRADING_DATE"}])
        stopped = analyze(self.folder, dates[-1])
        self.assertEqual((stopped["status"], stopped["end"]), ("STOP", dates[2]))
        self.assertEqual(stopped["issues"], [{"key": "daily/2020-01-04", "reason": "NON_SESSION_DATE"}])

    def test_extended_synthetic_panel_via_standalone_import(self):
        dates = panel.calendar_dates()
        synthetic_panel(self.folder, dates)
        spec = spec_from_file_location("hq_r63_sol_4", HERE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("missing role adapter")
        imported = module_from_spec(spec)
        spec.loader.exec_module(imported)
        result = imported.analyze(self.folder, "2020-12-30")
        self.assertEqual((result["status"], result["end"], result["summary"]["common_dates"]), ("OK", "2020-12-30", 253))
        self.assertEqual(result["summary"]["recorded_filled_orders"], 0)


class PriceLimitTest(unittest.TestCase):
    def test_ties_and_first_discrete_failures_for_buy_and_sell(self):
        def row(model, quantity, close, limit, filled):
            return {"model": model, "signal": "2019-12-31", "date": "2020-01-02", "security_id": f"SYNTHETIC.{model}",
                    "order": quantity, "limit_cents": limit, "close_cents": close, "fill": filled}

        orders = [row("B", 7, 1000, 1005, 7), row("H", -8, 2000, 1995, -8), row("M", 8, 1000, 999, 0)]
        result = slippage_bounds(orders)
        b_h = {record["unit"]: record for record in result["limit_pair_thresholds.csv"] if record["scope"] == "B-H"}
        self.assertEqual((b_h["CENTS_PER_SHARE"]["inclusive_upper"], b_h["CENTS_PER_SHARE"]["first_failing_whole_step"],
                          b_h["CENTS_PER_SHARE"]["boundary_witnesses"]), (5, 6, 2))
        self.assertEqual((b_h["BASIS_POINTS"]["inclusive_upper"], b_h["BASIS_POINTS"]["first_failing_whole_step"]),
                         (25, 26))
        cents_at_edge = [rec for rec in result["limit_witnesses.csv"] if (rec["scope"], rec["unit"], rec["case"]) ==
                         ("B-H", "CENTS_PER_SHARE", "ACTIVE_AT_INCLUSIVE_BOUNDARY")]
        self.assertEqual({r["stressed_price_cents"] for r in cents_at_edge}, {1005, 1995})
        self.assertIsNone(result["limit_order_margins.csv"][-1]["inclusive_limit_cents"])


if __name__ == "__main__":
    unittest.main()
