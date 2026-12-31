"""Авторские пробы порядка читателя, ключей выпуска и защиты сводок"""

import sys
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131.results.sol_4.test_size import frames
from r132 import feed
from r132.results.sol_4 import report, run
from r132.results.sol_4.api import first_drop_bp


class RunTest(unittest.TestCase):
    def test_orders_use_fixed_calendar_columns_and_prior_goals(self):
        job, signal, frame = frames()
        orders = dict.fromkeys(feed.BOOKS, {"x": (0.1, 0.05), "nav": 100.05, "prior": "STRICT"})
        trail = []
        apply_targets = run.target_weights

        def freeze(*args):
            trail.append("TARGET")
            return apply_targets(*args)

        def accounts(root, *, first, through):
            self.assertEqual(trail, ["TARGET"] * 4)
            self.assertEqual((first, through), (job["end"], job["end"]))
            return iter((frame,))

        with (
            patch.object(feed, "records", return_value=iter(((job, orders, None),))),
            patch.object(feed, "signals", return_value=iter((signal,))),
            patch.object(feed, "accounts", side_effect=accounts),
            patch.object(run, "target_weights", side_effect=freeze),
        ):
            study = run.analyze(Path(), job["day"], job["day"])
        self.assertEqual(tuple(study.orders[0]), ("day", "book", "bp", "positive", "missing"))
        self.assertEqual([(r["book"], r["bp"]) for r in study.orders],
                         [(book, bp) for book in feed.BOOKS for bp in feed.BPS])
        self.assertEqual(study.orders[2]["positive"], 1)
        self.assertEqual(study.orders[3]["positive"], 0)
        self.assertEqual(study.orders[3]["missing"], 1)
        self.assertEqual(study.totals["H", "STRICT", 5]["first_touches"], 1)

    def test_missing_frame_keeps_every_contract_key(self):
        job, signal, _ = frames()
        orders = dict.fromkeys(feed.BOOKS, {"x": (0.1, 0.05), "nav": 100.05, "prior": "STRICT"})
        with (
            patch.object(feed, "records", return_value=iter(((job, orders, None),))),
            patch.object(feed, "signals", return_value=iter((signal,))),
            patch.object(feed, "accounts", return_value=iter(())),
        ):
            study = run.analyze(Path(), job["day"], job["day"])
        self.assertEqual(len(study.orders), 28)
        self.assertTrue(all(r["positive"] is None and r["missing"] is None for r in study.orders))
        self.assertTrue(all(r["reason"] == "MISSING_FRAME" for r in study.stops))


    def test_bad_record_preserves_grid_and_later_book_slices(self):
        old, signal, frame = frames()
        first, final = old["day"], old["end"]
        job = old | {"day": final, "end": feed.END}
        signal = signal | {"day": final}
        sessions = feed.sessions(feed.END)
        span = sessions[sessions.index(final):]
        entry = frame["nominal"][0] | {"anchor": final, "date": span[1]}
        frame = {"start": final, "day": feed.END, "span": span, "nominal": [entry], "actions": []}
        orders = dict.fromkeys(feed.BOOKS, {"x": (0.1, 0.05), "nav": 100.05, "prior": "FLAT"})

        def records(root, *, first, through):
            if first == old["day"]:
                raise ValueError("Повреждено искусственное задание")
            yield job, orders, None

        with (
            patch.object(feed, "records", side_effect=records),
            patch.object(feed, "signals", return_value=iter((signal,))),
            patch.object(feed, "accounts", return_value=iter((frame,))),
        ):
            study = run.analyze(Path(), first, final)
        self.assertEqual(len(study.orders), 56)
        self.assertTrue(all(r["positive"] is None for r in study.orders[:28]))
        self.assertEqual(study.orders[28]["positive"], 1)
        self.assertEqual(report._group(study.totals, "H", "ALL", 0)["attempted"], 2)

    def test_control_mismatch_stops_before_altered_rates(self):
        job, signal, frame = frames()
        orders = {"x": (0.1, 0.05), "nav": 100.05, "prior": "STRICT"}
        weights = run.target_weights(job, signal, orders["x"])
        bad = {
            "positive": "2", "missing": "0", "targets": "2", "zero": "0",
            "prior": "STRICT", "calendar_prior": "STRICT", "priced_all": "True", "all_whole": "True",
        }
        study = run.Study()
        with patch.object(feed, "size_at", wraps=feed.size_at) as sized:
            run._book(study, job, signal, frame, "H", orders, weights, None, bad)
        self.assertEqual(sized.call_count, 1)
        self.assertEqual(len(study.orders), 7)
        self.assertTrue(all(row["reason"] == "STOP_R131_CONTROL" for row in study.stops))


class PublicationTest(unittest.TestCase):
    def test_singleton_interval_withheld_in_all_groups_until_new_support(self):
        study = run.Study()
        for prior in run.PRIORS:
            for bp in feed.BPS:
                study.totals["H", prior, bp] = Counter(
                    positive=10, zero=0, reduced=0 if bp == 0 else 4, missing=0,
                    attempted=1, ok=1, compared=1,
                )
        study.transitions["H", "STRICT", 1, "notional"].add(("2021-10-29", "A"))
        study.transitions["H", "STRICT", 10, "notional"].add(("2021-11-30", "B"))
        checks = report.availability(study, "H")
        self.assertFalse(checks[0]["notional"])
        self.assertTrue(checks[1]["notional"])
        self.assertTrue(checks[5]["notional"])
        self.assertFalse(checks[10]["notional"])
        rows = [r for r in report._metrics(study) if r["book"] == "H" and r["bp"] == 1]
        self.assertTrue(all(r["mean_nominal_usd"] == "WITHHELD" for r in rows))

    def test_signed_delta_in_pooled_group_does_not_disappear(self):
        study = run.Study()
        study.totals["E", "STRICT", 1]["net_nominal_delta"] = -4
        study.totals["E", "FLAT", 1]["net_nominal_delta"] = 1
        self.assertEqual(report._group(study.totals, "E", "ALL", 1)["net_nominal_delta"], -3)

    def test_threshold_from_integer_budget_keeps_exact_units(self):
        self.assertEqual(first_drop_bp(201, 10), Fraction(50))


if __name__ == "__main__":
    unittest.main()
