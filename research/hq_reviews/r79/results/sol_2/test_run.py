"""Авторские проверки изоляции дат, полноты покрытия и учета остатков."""

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from bridge import analyze, build_calendar, exit_evidence
from inputs import ACTIVE, DAILY, SESSIONS, InputIssue, Ledger, MODELS, Order, load, session_days
from run import run


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = {}
        cls.ledger = load(REPO, cls.hashes)
        cls.summary, cls.tables = analyze(cls.ledger)
        cls.catalog = {
            row["set_id"]: frozenset(filter(None, row["security_ids"].split("|")))
            for row in cls.tables["security_sets.csv"]
        }

    def test_calendar_contains_all_session_keys_and_independent_years(self):
        rows = self.tables["calendar.csv"]
        self.assertEqual(len(rows), 760)
        self.assertEqual(len({(r["year"], r["date"]) for r in rows}), 760)
        for year, count in (("2019", 253), ("2020", 254), ("2021", 253)):
            scoped = [row for row in rows if row["year"] == year]
            self.assertEqual(len(scoped), count)
            self.assertEqual(sum(r["signal_close"] for r in scoped), 12)
            self.assertEqual(sum(r["execution_of_signal"] is not None for r in scoped), 12)
            first = scoped[0]
            self.assertEqual(first["date"], str(int(year) - 1) + "-12-31")
            self.assertIsNone(first["preceding_signal"])
            self.assertFalse(self.catalog[first["cumulative_before_set"]])
            self.assertEqual(self.catalog[first["active_close_set"]], self.ledger.active[year, first["date"]])

    def test_future_lists_cannot_change_the_calendar_prefix(self):
        cut = "2021-08-31"
        dates = self.ledger.days["2021"]
        prefix = tuple(day for day in dates if day <= cut)
        changed = dict(self.ledger.active)
        for key in changed:
            if key[0] == "2021" and key[1] > cut:
                changed[key] = frozenset(f"SYNTHETIC_{i:02}" for i in range(16))
        removed = {key: value for key, value in changed.items() if key[1] <= cut}
        original = list(build_calendar({"2021": dates}, self.ledger.active))
        altered = list(build_calendar({"2021": dates}, changed))
        truncated = list(build_calendar({"2021": prefix}, removed))
        self.assertEqual(original[:len(prefix)], altered[:len(prefix)])
        self.assertEqual(truncated, original[:len(prefix)])
        self.assertNotEqual(altered[-1], original[-1])

    def test_every_day_uses_only_signals_available_at_that_phase(self):
        for row in self.tables["calendar.csv"]:
            year, day = row["year"], row["date"]
            earlier = [s for s in self.ledger.signals[year] if s < day]
            through = [s for s in self.ledger.signals[year] if s <= day]
            earlier_sets = [self.ledger.active[year, s] for s in earlier]
            through_sets = [self.ledger.active[year, s] for s in through]
            self.assertEqual(self.catalog[row["active_before_set"]], earlier_sets[-1] if earlier_sets else frozenset())
            self.assertEqual(self.catalog[row["cumulative_before_set"]], frozenset().union(*earlier_sets))
            self.assertEqual(self.catalog[row["active_close_set"]], through_sets[-1])
            self.assertEqual(self.catalog[row["cumulative_close_set"]], frozenset().union(*through_sets))

    def test_legacy_extra_keys_are_reproducible_from_the_set_references(self):
        actual, expected = set(), set()
        for row in self.tables["calendar.csv"]:
            year, day = row["year"], row["date"]
            pre = frozenset().union(*(self.ledger.pre[year, day, m].keys() for m in MODELS))
            post = frozenset().union(*(self.ledger.post[year, day, m].keys() for m in MODELS))
            self.assertEqual(self.catalog[row["legacy_pre_set"]], pre)
            self.assertEqual(self.catalog[row["legacy_post_set"]], post)
            added = self.catalog[row["legacy_pre_or_post_extra_vs_active_set"]]
            self.assertEqual(added, (pre | post) - self.catalog[row["active_close_set"]])
            self.assertFalse(self.catalog[row["legacy_pre_or_post_extra_vs_cumulative_set"]])
            actual.update((year, day, security) for security in added)
        for row in self.tables["exits.csv"]:
            for day in (row["signal"], row["next_session"]):
                expected.add((row["year"], day, row["security_id"]))
        self.assertEqual(len(actual), 288)
        self.assertEqual(actual, expected)

    def test_coverage_counts_unique_dated_keys_and_pooled_zero(self):
        x = self.summary["key_counts"]["closes"]["all"]
        self.assertEqual((x["active_keys"], x["cumulative_keys"], x["legacy_pre_or_post_keys"]), (12160, 28618, 10660))
        self.assertEqual(x["legacy_post_extra_vs_active"], 144)
        self.assertEqual(x["active_plus_legacy_pre_or_post_keys"], 12448)
        self.assertEqual(x["legacy_pre_or_post_extra_vs_cumulative"], 0)
        sig = self.summary["key_counts"]["signals"]["all"]
        self.assertEqual((sig["active_keys"], sig["active_without_legacy_holdings"]), (576, 265))
        self.assertEqual(self.summary["raw_price_availability"], "UNKNOWN")

    def test_complete_transition_and_exit_census(self):
        totals = self.summary["exit_counts"]["all"]
        self.assertEqual(totals["transitions"], 33)
        self.assertEqual(totals["dropped_signal_security"], 167)
        self.assertEqual(totals["dropped_held_in_at_least_one_book"], 144)
        self.assertEqual(totals["held_cases_by_book"], {"H": 120, "B": 74, "M": 119})
        self.assertEqual((totals["next_close_OK"], totals["next_close_STOP"], totals["right_censored"]), (313, 0, 0))
        for row in self.tables["exits.csv"]:
            self.assertEqual(row["required_change"], -row["signal_held"])
            self.assertEqual(row["archived_sent"], row["required_change"])
            self.assertEqual(row["archived_confirmed_fill"], row["required_change"])
            self.assertEqual(row["next_post"], 0)
            self.assertEqual(row["first_zero_close"], row["next_session"])
            self.assertEqual(row["sessions_signal_to_zero_or_censor"], 1)
            self.assertEqual(row["positive_closes_after_signal"], 0)

    def test_missing_archived_close_reports_key_and_scope(self):
        def read(path):
            with (REPO / path).open(newline="", encoding="utf-8") as stream:
                return list(csv.DictReader(stream))

        rows = read(DAILY)
        removed = rows.pop(0)
        with self.assertRaises(InputIssue) as err:
            session_days(read(SESSIONS), rows)
        issue = err.exception.as_row
        self.assertEqual(issue["status"], "UNKNOWN")
        self.assertEqual(issue["scope"], "calendar")
        self.assertEqual(issue["key"], (removed["year"], removed["date"], removed["model"]))

    def test_reproducibility_minimal_files_and_stopped_input(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertEqual(len(self.hashes), 8)
            for relative in self.hashes:
                item = path / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes((REPO / relative).read_bytes())
            first, second = path / "first", path / "second"
            self.assertEqual(run(path, first), "OK")
            self.assertEqual(run(path, second), "OK")
            a = {p.name: p.read_bytes() for p in first.iterdir()}
            self.assertEqual(a, {p.name: p.read_bytes() for p in second.iterdir()})
            chapter = a["section.md"].decode()
            self.assertIn(r"\setminus", chapter)
            self.assertIn("111 акций CUSIP.00846U101", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            original = (path / ACTIVE).read_bytes()
            (path / ACTIVE).write_bytes(original + b"\n")
            refused = path / "refused"
            self.assertEqual(run(path, refused), "STOP")
            issue = json.loads((refused / "summary.json").read_bytes())["issue"]
            self.assertEqual(issue["key"], ACTIVE)
            self.assertEqual(issue["scope"], "input provenance")
            (path / ACTIVE).unlink()
            unknown = path / "unknown"
            self.assertEqual(run(path, unknown), "UNKNOWN")
            self.assertEqual(json.loads((unknown / "summary.json").read_bytes())["issue"]["key"], ACTIVE)


class ResidualTests(unittest.TestCase):
    year = "2020"
    signal = "2020-02-28"
    days = ("2019-12-31", signal, "2020-03-02", "2020-03-03", "2020-12-31")
    code = "SYNTHETIC_01"
    model = "H"

    def make_ledger(self, order, after, later):
        base = (self.year, self.days[2], self.model)
        key = (self.year, self.signal, self.model, self.code)
        balances = (10, after, later, later)
        return Ledger(
            days={self.year: self.days}, signals={self.year: (self.signal,)},
            active={}, batches={(self.year, self.signal): self.days[2]},
            pre={base: {self.code: 10}},
            post={
                (self.year, day, self.model): {self.code: balance}
                for day, balance in zip(self.days[1:], balances, strict=True)
            },
            orders={} if order is None else {key: order},
        )

    def estimate(self, case):
        return exit_evidence(case, self.year, self.signal, self.model, self.code, 10, 1)

    def test_unsubmitted_exit_retains_position_and_is_right_censored(self):
        result = self.estimate(self.make_ledger(None, 10, 10))
        self.assertEqual(result["conditional_next_session_status"], "STOP")
        self.assertEqual(result["archived_fill_status"], "NOT_SUBMITTED")
        self.assertIsNone(result["archived_confirmed_fill"])
        self.assertIsNone(result["first_zero_close"])
        self.assertEqual(result["observed_to"], "2020-12-31")
        self.assertEqual(result["sessions_signal_to_zero_or_censor"], 3)
        self.assertTrue(result["right_censored"])

    def test_missing_own_fill_is_unknown_and_does_not_supply_zero_as_evidence(self):
        row = self.estimate(self.make_ledger(Order(-10, None, "SELL", "UNKNOWN", "ABSENT"), 10, 10))
        self.assertTrue(row["full_sale_submitted"])
        self.assertFalse(row["full_sale_recorded"])
        self.assertEqual(row["archived_fill_status"], "UNKNOWN")
        self.assertIsNone(row["archived_confirmed_fill"])
        self.assertEqual(row["next_post"], 10)
        self.assertEqual(row["conditional_next_session_status"], "STOP")

    def test_partial_fill_tracks_first_later_zero(self):
        row = self.estimate(self.make_ledger(Order(-10, -7, "SELL", "FILLED", "PRESENT"), 3, 0))
        self.assertEqual(row["conditional_next_session_status"], "STOP")
        self.assertEqual(row["first_zero_close"], "2020-03-03")
        self.assertEqual(row["sessions_signal_to_zero_or_censor"], 2)
        self.assertEqual(row["positive_closes_after_signal"], 1)
        self.assertFalse(row["right_censored"])

    def test_known_fill_must_reconcile_and_report_exit_scope(self):
        broken = self.make_ledger(Order(-10, -10, "SELL", "FILLED", "PRESENT"), 3, 0)
        with self.assertRaisesRegex(InputIssue, "does not reconcile") as err:
            self.estimate(broken)
        self.assertEqual(err.exception.as_row["scope"], "exit evidence")


if __name__ == "__main__":
    unittest.main()
