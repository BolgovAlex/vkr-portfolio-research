import csv
import importlib.util
import inspect
import json
import tempfile
import unittest
from pathlib import Path

from archive import (
    Feature, Outcome, compare_signals, count_after, dated_calendar, history_pools,
    observed_after, shift_month, signal_features,
)
from execution import band_distances, fill, prepare_orders, settle_orders
from run import R103, run
from stress import execute_trials, prepare_trials


class ExecutionTests(unittest.TestCase):
    def test_importlib_public_signature_and_output_types(self):
        path = Path(__file__).with_name("execution.py")
        spec = importlib.util.spec_from_file_location("r103_contract_execution", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(list(inspect.signature(module.fill).parameters), ["old", "target", "cash", "prices"])
        result = module.fill((0, 0), (0, 0), 0, (1000, 2000))
        self.assertEqual(result, {"submitted": (0, 0), "filled": (0, 0),
                                  "reserve": 0, "paid": 0, "sale": 0, "fee": 0})
        for field in ("submitted", "filled"):
            self.assertIs(type(result[field]), tuple)
            self.assertTrue(all(type(value) is int for value in result[field]))

    def test_rounding_bands_and_limit_touches(self):
        for bp, expected in ((1, (0, 0)), (5, (0, 1)), (10, (1, 2)), (25, (2, 5)), (9, (0, 1))):
            self.assertEqual(band_distances(band_bp=bp), expected)
        self.assertEqual(band_distances(band_cents=1), (1, 1))
        plan = prepare_orders((0, 2), (1, 0), 10_013_003)
        self.assertEqual(plan.limits, (1001, 1998))
        answer = settle_orders(plan, (1001, 1998))
        self.assertEqual(answer, {
            "submitted": (1, -2), "filled": (1, -2), "reserve": 10_013_003,
            "paid": 10_013_003, "sale": 39_948_012, "fee": 14_991,
        })
        self.assertEqual(settle_orders(plan, (1002, 1997))["filled"], (0, 0))

    def test_a_priority_and_cash_equal_or_one_short(self):
        price = (1000, 2000)
        exact = fill((0, 0), (1, 1), 30_039_009, price)
        shortage = fill((0, 0), (1, 1), 30_039_008, price)
        self.assertEqual(exact["submitted"], (1, 1))
        self.assertEqual(exact["reserve"], 30_039_009)
        self.assertEqual(shortage["submitted"], (1, 0))
        reversed_need = fill((0, 0), (2, 1), 30_039_009, price)
        self.assertEqual(reversed_need["submitted"], (2, 0))
        self.assertLessEqual(exact["paid"], exact["reserve"])

    def test_price_never_reallocates_reserved_orders(self):
        args = (0, 0), (1, 1), 30_039_008
        plan = prepare_orders(*args)
        visible_choices = [(1002, 2000), (998, 1998), (1000, 2003)]
        answers = [fill(*args, quotes) for quotes in visible_choices]
        self.assertEqual({row["submitted"] for row in answers}, {plan.submitted})
        self.assertEqual({row["reserve"] for row in answers}, {plan.reserve})
        self.assertEqual([row["filled"] for row in answers], [(0, 0), (1, 0), (1, 0)])

    def test_sale_cannot_increase_current_purchasing_cash(self):
        result = fill((0, 1), (1, 0), 0, (1000, 2000))
        self.assertEqual(result["submitted"], (0, -1))
        self.assertEqual(result["filled"], (0, -1))
        self.assertEqual(result["sale"], 19_994_000)
        self.assertEqual(result["fee"], 6000)
        self.assertEqual(result["paid"], 0)

    def test_missing_and_invalid_are_not_a_limit_miss(self):
        for prices in (None, (None, 2000), (1000, None)):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN prices"):
                fill((0, 0), (1, 0), 10_013_003, prices)
        for prices in ([1000, 2000], (1000,), (1000, 2000, 3000), (0, 2000), (-1, 2000),
                       (True, 2000), (1000.0, 2000)):
            with self.assertRaisesRegex(ValueError, "^STOP prices"):
                fill((0, 0), (1, 0), 10_013_003, prices)
        with self.assertRaisesRegex(ValueError, "^STOP old"):
            fill((0, False), (1, 0), 10_013_003, (1000, 2000))
        with self.assertRaisesRegex(ValueError, "^UNKNOWN cash"):
            fill((0, 0), (1, 0), None, (1000, 2000))
        with self.assertRaisesRegex(ValueError, "^STOP cash"):
            fill((0, 0), (1, 0), -1, (1000, 2000))

    def test_trial_independence_and_duplicate_months(self):
        signal = {"month": "1997-01", "mark_a": "1000", "mark_b": "2000"}
        price = {"month": "1997-01", "price_a": "1001", "price_b": "1998"}
        plans = prepare_trials([signal])
        self.assertEqual(len(plans), 20)
        executions = execute_trials(plans, [price])
        self.assertEqual(sum(row["filled"] != 0 for row in executions if row["band"] == "10_BP"), 4)
        with self.assertRaisesRegex(ValueError, "^STOP пустой или повторный"):
            prepare_trials([signal, signal])
        with self.assertRaisesRegex(ValueError, "^STOP дубликат"):
            execute_trials(plans, [price, price])
        with self.assertRaisesRegex(ValueError, "^UNKNOWN prices"):
            execute_trials(plans, [dict(price, price_b="")])


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.feat = Feature("S0", (253, 253, 253, 1, 0), (2, 3, 5))
        days = [shift_month("1990-01", offset) + "-28" for offset in range(64)]
        self.days = days
        self.cal = dated_calendar([{"signal": day, "intervals": "1"} for day in days])
        self.signals = {day: {"A": self.feat} for day in days}
        self.after = {day: {"A": Outcome(1, 1, 1, 1, 1)} for day in days[:-1]}
        self.dates = {a: (b[:7] + "-01", b) for a, b in zip(days[:-1], days[1:], strict=True)}

    def compute(self, *, features=None, after=None, dates=None):
        return history_pools(
            self.cal, self.signals if features is None else features,
            self.after if after is None else after, self.dates if dates is None else dates,
        )

    def test_h60_boundaries_and_strictly_old_outcomes(self):
        result = self.compute()
        self.assertIsNone(result[self.days[60]])
        self.assertEqual(result[self.days[61]]["base"], {"A"})
        after = dict(self.after)
        del after[self.days[60]]
        after[self.days[61]] = {"A": Outcome(0, 0, 0, 0, 0)}
        self.assertEqual(self.compute(after=after)[self.days[61]], result[self.days[61]])
        after[self.days[59]] = {"A": Outcome(1, 0, 0, 1, 1)}
        self.assertEqual(self.compute(after=after)[self.days[61]]["base"], set())

    def test_h60_requires_first_of_60_same_spell_and_proper_time(self):
        before = dict(self.signals)
        before[self.days[0]] = {"A": self.feat._replace(spell="FIRST")}
        self.assertEqual(self.compute(features=before)[self.days[61]]["base"], set())
        del before[self.days[0]]
        retained = {day: rows for day, rows in self.after.items() if day != self.days[0]}
        self.assertIsNone(self.compute(features=before, after=retained)[self.days[61]])
        dates = dict(self.dates)
        dates[self.days[59]] = (self.days[60], self.days[61])
        with self.assertRaisesRegex(ValueError, "^STOP прежний исход"):
            self.compute(dates=dates)

    def test_h60_source_and_candle_filters(self):
        altered = dict(self.after)
        altered[self.days[59]] = {"A": Outcome(1, 1, 1, 0, 1)}
        pool = self.compute(after=altered)[self.days[61]]
        self.assertEqual(pool, {"base": {"A"}, "bars": {"A"}, "one_source": set(), "both": set()})
        features = dict(self.signals)
        features[self.days[59]] = {"A": self.feat._replace(price_signature=(253, 253, 252, 1, 0))}
        pool = self.compute(features=features)[self.days[61]]
        self.assertEqual(pool, {"base": {"A"}, "bars": set(), "one_source": {"A"}, "both": set()})

    def test_shared_rank_change_deduplicated_and_price_mismatch_stops(self):
        current = {"X": self.feat._replace(ranks=(3, 4, 5)), "NEW": self.feat}
        previous = {"X": self.feat, "OLD": self.feat, "OLD_UNCOVERED": self.feat._replace(
            price_signature=(20, 20, 0, 1, 0))}
        result = compare_signals(current, previous)
        self.assertEqual(result["p_both"], 1)
        self.assertEqual(result["p_only_103"], {"NEW"})
        self.assertEqual(result["p_only_102"], {"OLD"})
        self.assertEqual(result["shared_p_rank_changed"], {"X"})
        self.assertEqual(sum(count for (_, a, b), count in result["transitions"].items() if a != b), 2)
        current["X"] = self.feat._replace(price_signature=(253, 253, 0, 1, 0))
        with self.assertRaisesRegex(ValueError, "^STOP ценовые маски"):
            compare_signals(current, previous)

    def test_future_flags_are_not_zero_when_absent(self):
        result = {"A": Outcome(0, 1, 1, 1, 1)}
        self.assertEqual(count_after({"A"}, result, "close_next"), (1, 0))
        self.assertEqual(count_after({"A", "B"}, result, "close_next"), (None, 1))

    def test_reject_duplicate_and_unverified_after_date(self):
        day = self.days[0]
        row = {"signal": day, "series": "A", "spell": "S0", "history_close": "253",
               "history_adj": "253", "history_bars": "253", "sources253": "1", "conflict": "0",
               "mom21_group": "2", "mom252_group": "3", "vol63_group": "5"}
        with self.assertRaisesRegex(ValueError, "^STOP неверный или повторный ключ"):
            signal_features([row, row], self.cal)
        future = {"signal": day, "series": "A", "next_session": day, "month_end": self.days[1],
                  **dict.fromkeys(Outcome._fields, "1")}
        with self.assertRaisesRegex(ValueError, "^STOP неверные даты исхода"):
            observed_after([future], self.cal, self.signals)


class ContractOutputTests(unittest.TestCase):
    def test_pinned_run(self):
        root = next(parent for parent in Path(__file__).resolve().parents if (parent / R103).is_dir())
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "result"
            run(root, output)
            self.check_outputs(output)

    def check_outputs(self, output):
        summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["market_run"], "STOP")
        self.assertEqual(summary["archive"]["pairwise_h60"]["months"], 250)
        self.assertEqual(summary["archive"]["pairwise_h60"]["h60_both"], 72652)
        self.assertEqual(summary["archive"]["p_missing_next"], 117)
        self.assertEqual(summary["archive"]["p_missing_end"], 590)
        self.assertEqual(summary["archive"]["composition_by_period"]["EARLY_37"]["p_both"], 8459)
        self.assertEqual(summary["archive"]["composition_by_period"]["EARLY_37"]["shared_p_rank_changed"], 2449)
        self.assertEqual(summary["archive"]["composition_by_period"]["LATER_263"]["shared_p_rank_changed"], 12658)
        self.assertEqual([row["limit_misses"] for row in summary["synthetic_bands"]], [439, 364, 160, 0, 236])
        fifty = [row for row in summary["window_sensitivity"] if row["years"] == 50]
        self.assertEqual([row["h60_ge16_months"] for row in fifty], [562, 250, 501, 183])
        self.assertEqual(summary["archive"]["link_queue_series"], 517)
        self.assertEqual(summary["synthetic_isolated_trials"], 6000)
        with (output / "months.csv").open(newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            self.assertEqual((reader.fieldnames or [])[:10], [
                "signal", "return_month", "rows", "p", "h60", "p_missing_next", "p_missing_end",
                "p_only_103", "p_only_102", "shared_p_rank_changed",
            ])
            months = list(reader)
        self.assertEqual(len(months), 600)
        self.assertEqual(sum(row["p_only_103"] != "" for row in months), 300)
        self.assertEqual(months[0]["h60"], "")
        self.assertEqual(months[-1]["return_month"], "2021-12")
        with (output / "archive_comparison.csv").open(newline="", encoding="utf-8") as file:
            monthly = list(csv.DictReader(file))
        self.assertEqual(len(monthly), 300)
        self.assertTrue(all(row["h60_102"] == row["h60_103"] == "" for row in monthly[:50]))
        self.assertEqual(monthly[50]["signal"], "2001-02-28")
        examples = json.loads((output / "contract_examples.json").read_text(encoding="utf-8"))
        self.assertEqual([case["status"] for case in examples], ["OK", "OK", "OK", "UNKNOWN", "STOP"])


if __name__ == "__main__":
    unittest.main()
