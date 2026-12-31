"""Авторские пробы точного счета и разделения сигнала и правого края"""

import json
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129 import feed
from r129.results.sol_4 import run
from r129.results.sol_4.api import VERSIONS, evaluate
from r129.results.sol_4.report import WITHHELD, public_month

START, END = "2021-11-30", "2021-12-31"
F = Fraction


def estimate(*, leaving=False, **values):
    return {"leaving": leaving, "values": dict.fromkeys(VERSIONS) | values}


def pair(rows):
    signal = {"day": START, "members": {key: {} for key in rows}}
    outcome = {"start": START, "day": END, "rows": rows}
    return signal, outcome


def member(*, values=None, permno="P", cusip=None):
    return {
        "observed": False, "permno": permno, "cusip": cusip,
        "values": dict.fromkeys(feed.FIELDS, 0) | (values or {}),
    }


class EvaluateTest(unittest.TestCase):
    def test_exact_contribution_uses_original_capital_and_keeps_zero(self):
        signal, outcome = pair({
            "A": estimate(snapshot=0, s02="0.03"),
            "B": estimate(snapshot=0.1, s02=0, leaving=True),
            "C": estimate(),
        })
        weights = {"A": F(1, 5), "B": F(3, 10), "C": F(0)}
        before = deepcopy((signal, weights, outcome))
        result = evaluate(signal, weights, outcome)
        self.assertEqual(result["snapshot"], {
            "known_weight": F(1, 2), "unknown_weight": F(0), "exit_unknown_weight": F(0),
            "known_contribution": F(3, 100), "exact": F(3, 100),
            "flat": F(3, 100), "exit_loss": F(3, 100),
        })
        self.assertEqual(result["s02"]["exact"], F(3, 500))
        self.assertEqual(result["coverage"]["any_weight"], F(1, 2))
        self.assertEqual((signal, weights, outcome), before)

    def test_only_unknown_exits_change_the_scenario(self):
        signal, outcome = pair({
            "A": estimate(snapshot="0.10"),
            "B": estimate(leaving=True, s02=0.02),
            "C": estimate(),
            "D": estimate(snapshot=-0.02, leaving=True),
        })
        weights = {"A": F(2, 5), "B": F(1, 10), "C": F(1, 5), "D": F(1, 10)}
        result = evaluate(signal, weights, outcome)
        self.assertEqual(result["snapshot"], {
            "known_weight": F(1, 2), "unknown_weight": F(3, 10),
            "exit_unknown_weight": F(1, 10), "known_contribution": F(19, 500),
            "exact": None, "flat": F(19, 500), "exit_loss": -F(31, 500),
        })
        self.assertEqual(result["s02"]["known_weight"], F(1, 10))
        self.assertEqual(result["s02"]["exit_unknown_weight"], F(1, 10))
        self.assertEqual(result["s02"]["flat"], F(1, 500))

    def test_whole_positive_equity_unknown_even_with_zero_weight_quotes(self):
        signal, outcome = pair({
            "A": estimate(leaving=True),
            "B": estimate(snapshot=0.07, s02=0.01),
        })
        result = evaluate(signal, {"A": F(3, 10), "B": F(0)}, outcome)
        self.assertEqual(result["snapshot"], {
            "known_weight": F(0), "unknown_weight": F(3, 10), "exit_unknown_weight": F(3, 10),
            "known_contribution": F(0), "exact": None, "flat": None, "exit_loss": None,
        })
        self.assertEqual(result["coverage"], {
            "any_weight": F(0), "positive_lower": F(0), "positive_upper": F(3, 10),
        })

    def test_cash_only_is_known_zero(self):
        signal, outcome = pair({"A": estimate(leaving=True)})
        result = evaluate(signal, {"A": F(0)}, outcome)
        for version in ("snapshot", "s02"):
            self.assertEqual(result[version]["exact"], F(0))
            self.assertEqual(result[version]["flat"], F(0))
            self.assertEqual(result[version]["exit_loss"], F(0))
        self.assertTrue(all(value == 0 for value in result["coverage"].values()))

    def test_sign_bounds_include_disagreement_and_exclude_confirmed_zero(self):
        signal, outcome = pair({
            "A": estimate(s03=0.5, yahoo=0.1),
            "B": estimate(snapshot=0.02, s02=-0.04),
            "C": estimate(snapshot=0, s02=0),
            "D": estimate(s03=-0.02, s02=0),
            "E": estimate(),
            "F": estimate(snapshot=0.01, s02=0),
            "G": estimate(snapshot=-0.01, s02=-0.02),
        })
        result = evaluate(signal, dict.fromkeys(signal["members"], F(1, 10)), outcome)
        self.assertEqual(result["coverage"], {
            "any_weight": F(3, 5), "positive_lower": F(1, 10), "positive_upper": F(1, 2),
        })
        self.assertEqual(result["snapshot"]["known_contribution"], F(1, 500))

    def test_structural_errors_are_distinct_from_unknown_outcomes(self):
        signal, outcome = pair({"A": estimate()})
        with self.assertRaisesRegex(ValueError, "состав"):
            evaluate(signal, {}, outcome)
        for day in ("2021-11-29", "2021-12-32", "2022-01-31"):
            with self.subTest(day=day):
                with self.assertRaises(ValueError):
                    evaluate(signal, {"A": F(0)}, outcome | {"day": day})
        with self.assertRaisesRegex(ValueError, "соседняя"):
            evaluate(signal, {"A": F(0)}, outcome | {"start": "2021-10-29"})
        absent = deepcopy(outcome)
        del absent["rows"]["A"]["values"]["s02"]
        with self.assertRaisesRegex(ValueError, "перечень версий"):
            evaluate(signal, {"A": F(0)}, absent)

    def test_requires_adjacent_calendar_closes_on_both_edges(self):
        signal, outcome = pair({"A": estimate(snapshot="0.02")})
        weights = {"A": F(1, 10)}
        self.assertEqual(evaluate(signal, weights, outcome)["snapshot"]["exact"], F(1, 500))
        with self.assertRaisesRegex(ValueError, "соседняя"):
            evaluate(signal, weights, outcome | {"day": "2021-12-01"})
        for start in ("2021-11-29", END):
            with self.subTest(start=start):
                with self.assertRaisesRegex(ValueError, "signal.day"):
                    evaluate(signal | {"day": start}, weights, outcome | {"start": start})
        start = "2021-10-29"
        with self.assertRaisesRegex(ValueError, "соседняя"):
            evaluate(signal | {"day": start}, weights, outcome | {"start": start})

    def test_invalid_weights_and_nonfinite_observation(self):
        signal, outcome = pair({"A": estimate()})
        for weight in (F(-1, 2), F(21, 20), None, True, float("nan")):
            with self.subTest(weight=weight):
                with self.assertRaisesRegex(ValueError, "weights"):
                    evaluate(signal, {"A": weight}, outcome)
        signal, outcome = pair({"A": estimate(snapshot=float("inf"))})
        with self.assertRaisesRegex(ValueError, "конечное число"):
            evaluate(signal, {"A": F(0)}, outcome)

    def test_exits_in_a_version_use_exact_planned_difference(self):
        self.assertEqual(run._scenario_switch(F(3, 100), F(-1, 100)), "STRICT")
        self.assertEqual(run._scenario_switch(F(3, 100), F(0)), "TOUCH")
        self.assertEqual(run._scenario_switch(F(0), F(-3, 100)), "TOUCH")
        self.assertEqual(run._scenario_switch(F(0), F(0)), "UNCHANGED")
        self.assertEqual(run._scenario_switch(None, None), "UNKNOWN")


class StartAndReplayTest(unittest.TestCase):
    def test_core_requires_first_eight_and_uses_either_key(self):
        core_only = member(values={feed.FIELDS[8]: None})
        unready = member(values={feed.FIELDS[0]: None})
        signal = {
            "day": START,
            "members": {
                "A": core_only,
                "B": unready,
                "C": member(permno=None, cusip="C"),
                "D": member(permno=None, cusip=None),
            },
        }
        counts, controls = run.start_controls(signal)
        self.assertEqual(counts, {"members": 4, "core": 2, "full_id": 1})
        self.assertEqual(controls["CORE"]["weights"], {
            "A": F(1, 10), "B": F(0), "C": F(1, 10), "D": F(0),
        })
        self.assertEqual(controls["CORE"]["cash"], F(4, 5))
        self.assertEqual(controls["ALL"]["cash"], F(3, 5))

    def test_equal_cap_for_eight_or_more_and_empty_cash(self):
        for size in (0, 3, 8, 10):
            with self.subTest(size=size):
                signal = {"day": START, "members": {str(n): member() for n in range(size)}}
                _, controls = run.start_controls(signal)
                for mode in run.MODES:
                    result = controls[mode]
                    self.assertEqual(result["cash"], F(1) - min(F(4, 5), F(size, 10)))
                    self.assertEqual(result["status"], "OK" if size else "EMPTY")
                    self.assertEqual(result["cash"] + sum(result["weights"].values()), 1)

    @staticmethod
    def _fixture_blocks(name, days, root):
        data = json.loads((root / f"{name}.json").read_text(encoding="utf-8"))
        return iter(data[day] for day in days)

    def test_signal_unchanged_when_physical_right_block_replaced_and_removed(self):
        with TemporaryDirectory() as work:
            data = Path(work)
            start, end = feed.FIRST, feed.CALENDAR[1]
            signal = {"day": start, "members": {"A": member()}}
            outcome = {
                "start": start, "day": end, "rows": {"A": estimate(snapshot=0.1, s02=0)},
            }
            (data / "signals.json").write_text(json.dumps({start: signal}), encoding="utf-8")
            physical_right = data / "outcomes.json"
            physical_right.write_text(json.dumps({end: outcome}), encoding="utf-8")
            with patch.object(feed, "blocks", side_effect=self._fixture_blocks) as calls:
                before = run._boundary(data, (start,))
                first, _, _ = run.analyze(data, first=start, through=start, boundary=before)
                outcome["rows"]["A"] = estimate(snapshot=-0.1, leaving=True)
                physical_right.write_text(json.dumps({end: outcome}), encoding="utf-8")
                after = run._boundary(data, (start,))
                second, _, _ = run.analyze(data, first=start, through=start, boundary=after)
                physical_right.unlink()
                without_end = run._boundary(data, (start,))
                self.assertEqual(before, after)
                self.assertEqual(after, without_end)
                self.assertEqual(first[0]["known_weight"], second[0]["known_weight"])
                self.assertEqual((first[0]["exact"], second[0]["exact"]), (F(1, 100), -F(1, 100)))
                self.assertEqual(calls.call_args.args[:2], ("signals", (start,)))

    def test_outcome_requested_after_weights_and_last_e_is_december(self):
        for index in (0, len(feed.DAYS) - 1):
            with self.subTest(index=index):
                start, end = feed.CALENDAR[index : index + 2]
                signal = {"day": start, "members": {"A": member()}}
                outcome = {
                    "start": start, "day": end, "rows": {"A": estimate(s02=0)},
                }
                ready = []

                def make_weights(frame):
                    ready.append(True)
                    return original(frame)

                def right(root, *, first, through):
                    self.assertEqual((first, through), (end, end))
                    self.assertEqual(ready, [True])
                    return iter((outcome,))

                original = run.start_controls
                with (
                    patch.object(feed, "signals", return_value=iter((signal,))),
                    patch.object(feed, "outcomes", side_effect=right),
                    patch.object(run, "start_controls", side_effect=make_weights),
                ):
                    months, coverage, _ = run.analyze(Path(), first=start, through=start)
                self.assertEqual(len(months), 4)
                self.assertEqual(len(coverage), 2)
                self.assertEqual(months[1]["version"], "s02")
                self.assertEqual(months[1]["exact"], F(0))

    def test_publication_hides_exact_single_and_differenced_observation(self):
        signal = {
            "day": START,
            "members": {
                "A": member(), "B": member(),
                "C": member(values={feed.FIELDS[0]: None}),
            },
        }
        outcome = {
            "start": START, "day": END,
            "rows": {
                "A": estimate(snapshot=0.1, s02=0.06),
                "B": estimate(snapshot=0.2),
                "C": estimate(snapshot=0.3),
            },
        }
        _, controls = run.start_controls(signal)
        months, _ = run._monthly(signal, outcome, controls)
        rows = {(row["mode"], row["version"]): row for row in months}
        all_snapshot = rows["ALL", "snapshot"]
        core_snapshot = rows["CORE", "snapshot"]
        self.assertEqual(public_month(all_snapshot)["exact"], F(3, 50))
        self.assertEqual(core_snapshot["exact"], F(3, 100))
        self.assertEqual(public_month(core_snapshot)["exact"], WITHHELD)
        self.assertEqual(core_snapshot["publication"], "SINGLE_COMPLEMENT")
        for mode in run.MODES:
            row = rows[mode, "s02"]
            published = public_month(row)
            self.assertEqual(published["publication"], "SINGLE_OBSERVATION")
            self.assertEqual(published["known_contribution"], WITHHELD)
            self.assertEqual(published["scenario_spread"], F(0))
            self.assertEqual(published["result_status"], "PARTIAL")

    def test_extra_signal_fails_calendar_contract(self):
        start, end = feed.CALENDAR[:2]
        signal = {"day": start, "members": {}}
        outcome = {"start": start, "day": end, "rows": {}}
        with (
            patch.object(feed, "signals", return_value=iter((signal, signal))),
            patch.object(feed, "outcomes", return_value=iter((outcome,))),
        ):
            with self.assertRaises(ValueError):
                run.analyze(Path(), first=start, through=start)


if __name__ == "__main__":
    unittest.main()
