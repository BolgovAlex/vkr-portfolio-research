import csv
import json
import shutil
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import report
import run


ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / run.R68 / "shared"
USD = 1_000_000


class Arithmetic(unittest.TestCase):
    def setUp(self):
        days = ["2019-12-31", "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]
        micro = [
            # Касса, акции, выручка к расчету, права, NAV, переоценка, новые права, выплата, комиссия, оборот
            (100000, 0, 0, 0, 100000, 0, 0, 0, 0, 0),
            (89997, 10000, 0, 6, 100003, 0, 6, 0, 3, 10000),
            (90003, 6000, Fraction(19994, 5), 0, Fraction(500009, 5), 0, 0, 6, Fraction(6, 5), 4000),
            (90003, 6000, Fraction(19994, 5), 0, Fraction(500009, 5), 0, 0, 0, 0, 0),
            (90003, 6000, Fraction(19994, 5), 0, Fraction(500009, 5), 0, 0, 0, 0, 0),
            (Fraction(470009, 5), 6000, 0, 0, Fraction(500009, 5), 0, 0, 0, 0, 0),
        ]
        daily = {("B", d): {n: str(int(x * USD)) for n, x in zip((*adapter.BALANCES, *adapter.FLOWS), values, strict=True)}
                 for d, values in zip(days, micro, strict=True)}
        orders = [{"security_id": "TEST", "execution": "2020-01-02", "filled": 100, "nominal_micro": 10_000 * USD},
                  {"security_id": "TEST", "execution": "2020-01-03", "filled": -40, "nominal_micro": 4000 * USD,
                   "release": "2020-01-08"}]
        self.rows = {x["date"]: x for x in adapter.records(daily, "B", days, orders)}

    def test_paid_today_is_absent_from_open_cash(self):
        r = self.rows["2020-01-03"]
        self.assertEqual(r["paid_micro"], 6 * USD)
        self.assertEqual(r["opening"].at(10), 89990 * USD)
        self.assertEqual(r["cash"].at(10), 89996 * USD)

    def test_sale_fee_stays_in_receivable_until_release(self):
        trade, interim, release = (self.rows[d] for d in ("2020-01-03", "2020-01-07", "2020-01-08"))
        self.assertEqual(trade["cash"].per_bp_micro, -USD)
        self.assertEqual(trade["pending"].at(10), 3996 * USD)
        self.assertEqual(interim["pending"].at(10), 3996 * USD)
        self.assertEqual(release["opening"].at(10) - interim["cash"].at(10), 3996 * USD)
        self.assertEqual(release["cash"].per_bp_micro, -1_400_000)
        self.assertEqual(release["pending"].at(10), 0)

    def test_rational_capacity_and_boundary_witness(self):
        c = adapter.Constraint("B", "2020-01-03", "SIGNAL_RESERVE", adapter.Affine(1000, -10), adapter.Affine(900, 2))
        proof = report.witness([c], c)
        self.assertEqual(c.limit, Fraction(25, 3))
        self.assertEqual(proof["at_boundary"]["margin_micro"], 0)
        self.assertEqual(proof["beyond_boundary"]["margin_micro"], Fraction(-3, 2500))
        self.assertEqual(proof["beyond_boundary"]["status"], "STOP")

    def test_prior_constraint_limits_later_packages(self):
        early = adapter.Constraint("B", "2020-01-03", "SIGNAL_RESERVE", adapter.Affine(10, -5), adapter.ZERO)
        late = adapter.Constraint("B", "2020-01-31", "SIGNAL_RESERVE", adapter.Affine(100, -5), adapter.ZERO)
        self.assertEqual(late.margin(10), 50)
        self.assertEqual(adapter.binding([early, late]), early)
        self.assertEqual(adapter.failure([early, late], 10), early)
        free = adapter.Constraint("B", "2020-01-03", "OPEN", adapter.Affine(5, 0), adapter.ZERO)
        self.assertIsNone(adapter.binding([free]))


class PublishedYear(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = adapter.analyze(SHARED)
        cls.limits = report.endpoints(cls.data)
        cls.fees = list(report.fees_output(cls.data))
        cls.pairs = list(report.pair_output(cls.data, cls.limits, cls.fees))
        cls.sample = report.example(cls.data, report.shared_bound(cls.limits))
        cls.capacity = list(report.capacity_output(cls.data))

    def test_all_daily_cash_and_pending_close_at_original_rate(self):
        self.assertEqual(self.data["status"], "OK")
        rows = list(report.cash_output(self.data))
        self.assertEqual(len(rows), 759)
        self.assertTrue(all(r["cash_at_3bp_micro"] == r["recorded_cash_micro"] and
                            r["pending_at_3bp_micro"] == r["recorded_pending_micro"] for r in rows))

    def test_matches_published_independent_control(self):
        proof = json.loads((ROOT / run.MEASURES).read_text(encoding="utf-8"))
        report.verify_control(self.data, proof, self.pairs)
        self.assertEqual({m: v["commission_micro"] for m, v in self.data["totals"].items()},
                         {"B": 267_261_186, "H": 183_379_530, "M": 191_061_897})

    def test_all_submissions_but_no_fee_for_rejections(self):
        orders = list(report.order_output(self.data))
        self.assertEqual((len(orders), sum(r["filled"] != 0 for r in orders)), (431, 409))
        self.assertTrue(all(r[f"fee_at_{k}bp_micro"] == 0 for r in orders if not r["filled"] for k in adapter.RATES))
        self.assertEqual({r["side"] for r in orders if not r["filled"]}, {"BUY", "SELL"})

    def test_rejected_posted_buy_still_uses_limit_reserve(self):
        r = next(x for x in self.data["orders"] if x["side"] == "BUY" and not x["filled"])
        package = [x for x in self.data["orders"] if (x["model"], x["signal"]) == (r["model"], r["signal"])]
        held = self.data["reserves"][r["model"]][r["signal"]]
        self.assertEqual(held.required.zero_micro, sum(x["limit_buy_micro"] for x in package))
        self.assertGreater(held.required.zero_micro, sum(x["limit_buy_micro"] for x in package if x["filled"]))

    def test_each_book_has_exact_binding_signal(self):
        found = {m: (c.date, c.phase, c.limit) for m, c in self.limits.items()}
        self.assertEqual(found, {
            "B": ("2020-11-30", "SIGNAL_RESERVE", Fraction(70541875, 10318167)),
            "H": ("2020-09-30", "SIGNAL_RESERVE", Fraction(198002500, 15679481)),
            "M": ("2020-09-30", "SIGNAL_RESERVE", Fraction(247167500, 16261381)),
        })
        self.assertEqual(report.capacity_summary(self.data, self.limits)["common"]["upper_bp_exact"], "70541875/10318167")

    def test_all_witnesses_satisfy_intersection_at_exact_rate(self):
        summary = report.capacity_summary(self.data, self.limits)
        for witness in [summary["common"], *summary["books"].values()]:
            self.assertEqual(witness["at_boundary"]["status"], "PASS")
            self.assertEqual(witness["at_boundary"]["margin_micro_exact"], "0")
            self.assertEqual(witness["beyond_boundary"]["status"], "STOP")
            self.assertLess(witness["beyond_boundary"]["margin_micro"], 0)

    def test_first_inadmissible_signals_on_rate_grid(self):
        found = {(r["model"], r["rate_bp"]): r["first_inadmissible_signal"] for r in self.fees}
        self.assertTrue(all(found[m, f] == "NONE" for m in adapter.BOOKS for f in (0, 3, 5)))
        self.assertEqual([found[m, 10] for m in adapter.BOOKS], ["2020-11-30", "NONE", "NONE"])
        self.assertEqual([found[m, 25] for m in adapter.BOOKS], ["2020-02-28", "2020-06-30", "2020-02-28"])
        self.assertEqual([found[m, 50] for m in adapter.BOOKS], ["2020-02-28", "2020-01-31", "2020-01-31"])

    def test_package_prefix_cannot_resume_after_earlier_failure(self):
        rows = [r for r in self.capacity if r["model"] == "B"]
        self.assertEqual(len(rows), 12)
        first = next(i for i, r in enumerate(rows) if r["signal"] == "2020-02-28")
        self.assertTrue(all(r["prefix_at_25bp"] == "PASS" for r in rows[:first]))
        self.assertTrue(all(r["prefix_at_25bp"] == "STOP" for r in rows[first:]))
        self.assertTrue(any(r["margin_at_25bp_micro"] >= 0 for r in rows[first:]))

    def test_known_execution_cost_is_not_the_signal_reserve(self):
        item = self.sample["rows"][1]
        self.assertEqual((self.sample["signal"], self.sample["execution"], self.sample["release"]),
                         ("2020-11-30", "2020-12-01", "2020-12-04"))
        self.assertEqual(item["signal_margin_micro"], -261_118_360)
        self.assertLessEqual(item["buy_micro"] + item["buy_fee_micro"], item["execution_open_cash_micro"])
        self.assertEqual(item["sell_net_release_micro"], item["execution_pending_micro"])
        self.assertEqual(item["release_open_cash_micro"] - item["execution_end_cash_micro"], item["sell_net_release_micro"])

    def test_pair_roots_and_funded_domain_are_distinct(self):
        ten = {r["pair"]: r for r in self.pairs if r["rate_bp"] == 10}
        self.assertEqual(ten["B-M"]["fixed_total_gap_micro"], 3_911_067_370)
        self.assertEqual(ten["B-M"]["equal_rate_bp_exact"], "4165065000/25399763")
        self.assertEqual(ten["B-H"]["equal_rate_bp_exact"], "489623125/3495069")
        self.assertEqual(ten["H-M"]["equal_rate_status"], "NEGATIVE_RATE")
        self.assertTrue(all(not r["equal_rate_pair_fundable"] for r in ten.values()))
        self.assertEqual(ten["B-M"]["common_reserve_status"], "STOP")
        self.assertEqual(ten["H-M"]["pair_reserve_status"], "PASS")

    def test_static_cost_and_adaptive_status_never_conflated(self):
        self.assertTrue(all(r["algebra_status"] == "OK" for r in self.fees))
        self.assertTrue(all(r["adaptive_path_status"] == "UNKNOWN" for r in self.fees if r["rate_bp"] != 3))
        self.assertTrue(all(r["adaptive_path_status"] == "OBSERVED_CONDITIONAL_3BP" for r in self.fees if r["rate_bp"] == 3))


class SourceChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def mutate(self, filename, mutate_rows):
        for name in ("accounts.csv", "orders.csv", "batches.csv"):
            shutil.copyfile(SHARED / name, self.root / name)
        path = self.root / filename
        with path.open(newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames
            rows = list(reader)
        mutate_rows(rows)
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fields)
            writer.writeheader()
            writer.writerows(rows)
        return adapter.analyze(self.root)

    def test_missing_sale_release_is_unknown(self):
        def edit(rows):
            next(r for r in rows if int(r["filled"]) < 0)["release"] = ""
        result = self.mutate("orders.csv", edit)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertTrue(result["issues"][0]["key"].endswith("/release"))

    def test_broken_baseline_cash_is_identified_to_day(self):
        def edit(rows):
            rows[3]["cash_micro"] = str(int(rows[3]["cash_micro"]) + 1)
        result = self.mutate("accounts.csv", edit)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], "accounts.csv/H/2020-01-02/cash_micro")

    def test_mismatched_sale_fee_stops_on_order(self):
        def edit(rows):
            r = next(r for r in rows if int(r["filled"]) < 0)
            r["fee_micro"] = str(int(r["fee_micro"]) + 1)
        result = self.mutate("orders.csv", edit)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/fee_micro"))

    def test_bad_hash_distinct_from_missing_input(self):
        manifest, issue = run.verify_inputs(ROOT)
        self.assertIsNone(issue)
        path = next(iter(manifest))
        self.assertEqual(run.verify_inputs(self.root)[1]["status"], "UNKNOWN")
        f = self.root / path
        f.parent.mkdir(parents=True)
        f.write_text("changed", encoding="utf-8")
        self.assertEqual(run.verify_inputs(self.root)[1]["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
