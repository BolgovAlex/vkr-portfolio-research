import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129.results.sol_3.api import SessionCalendar
from r132 import feed
from r132.results.sol_3 import audit
from r132.results.sol_3.api import cash_month, cash_weights, removed_quantities


OLD = "2021-10-29"
ENTRY = "2021-11-01"
MID = "2021-11-15"
END = "2021-11-30"
SHARED = "2021-12-01"
PAY = "2021-12-02"
LAST = "2021-12-31"
SID = "CUSIP.ZZ0000001"
SESSIONS = SessionCalendar((OLD, ENTRY, MID, END, SHARED, PAY, LAST))
SIGNAL_FIELDS = (
    "momentum_21", "momentum_63", "momentum_126", "momentum_252", "volatility_21_annualized",
    "volatility_63_annualized", "drawdown_252", "rsi_14", "relative_volume_20",
    "parkinson_21_annualized", "atr_14_pct",
)


def _series(snapshot=None, s02=None, leaving=None):
    return dict(values=dict(snapshot=snapshot, s02=s02), leaving=leaving)


class CashTests(unittest.TestCase):
    def test_partial_coverage_and_one_missing_exit(self):
        fixed = cash_weights(dict(members=dict.fromkeys(("A", "B", "C"))))
        value = cash_month(fixed, dict(day="2021-10-29", rows={
            "A": _series(snapshot="0.25", leaving=False), "B": _series(leaving=True),
        }), "2021-10-29")
        self.assertEqual(value["assigned"], Fraction(3, 10))
        self.assertEqual(value["flat"], Fraction(1, 40))
        self.assertEqual(value["exit_loss"], Fraction(-3, 40))
        self.assertEqual(value["bucket"]["left"]["unknown_weight"], Fraction(1, 10))
        self.assertEqual(value["bucket"]["unknown_link"]["unknown_weight"], Fraction(1, 10))
        self.assertIsNone(value["exact"])

    def test_empty_coverage_keeps_scenarios_unknown_and_zero_is_known(self):
        for weights in ({}, {"A": Fraction(1, 10)}):
            value = cash_month(weights, None, LAST)
            self.assertEqual([value[k] for k in ("exact", "flat", "exit_loss")], [None] * 3)
        value = cash_month({"A": Fraction(1, 10)}, dict(day=LAST, rows={
            "A": _series(snapshot="1", s02="0", leaving=None),
        }), LAST)
        self.assertEqual(value["series"], "s02")
        self.assertEqual(value["status"], "FULL")
        self.assertEqual(value["exact"], 0)
        self.assertEqual(value["bucket"]["unknown_link"]["known"], 1)

    def test_fixed_weights_ignore_removed_answer_and_use_full_denominator(self):
        signal = dict(members=dict.fromkeys(f"ZZ{i}" for i in range(10)))
        vals = dict(day=END, rows={"ZZ0": _series(s02="0.20", leaving=False)})
        copy = deepcopy(signal)
        frozen = cash_weights(signal)
        before = cash_month(frozen, vals, END)
        vals["rows"].clear()
        after = cash_month(frozen, vals, END)
        self.assertEqual(cash_weights(signal), frozen)
        self.assertEqual(signal, copy)
        self.assertEqual(before["flat"], Fraction(2, 125))
        self.assertIsNone(after["flat"])
        self.assertEqual(after["unknown_weight"], Fraction(4, 5))

    def test_longest_run_depends_only_on_ready_and_empty_denominator(self):
        class Fixture:
            CALENDAR = tuple(f"{1900 + i // 12}-{i % 12 + 1:02d}-28" for i in range(301))
            DAYS = CALENDAR[:-1]

            def records(self, root):
                for i, (day, end) in enumerate(zip(self.DAYS, self.CALENDAR[1:])):
                    yield dict(day=day, end=end, ready=i not in (0, 3) and not 10 <= i < 73), None, None

            def signals(self, root):
                for day in self.DAYS:
                    yield dict(day=day, members={"A": {}})

            def outcomes(self, root):
                raise AssertionError("OUTCOME_BEFORE_FREEZE")

        fixed, block = audit.freeze_cash(Fixture(), None)
        self.assertEqual((len(fixed), len(block)), (65, 63))
        self.assertEqual(min(block), Fixture.DAYS[10])
        report = audit.cash_summary([], [])
        self.assertIsNone(report["all"]["scenarios"]["flat"]["mean_bp"])
        self.assertIsNone(report["long_block"]["coverage_pct"])


class FixtureSizes:
    BOOKS = ("E",)
    BPS = (0, 1, 100)
    size_at = staticmethod(feed.size_at)


def _nominal(day, anchor=OLD, kind="path", price="10"):
    return dict(date=day, anchor=anchor, kind=kind, security_id=SID,
                quote="conditional_nominal_vendor_close", price=price,
                basis_failure=False, cash_failure=False, factor="1")


def _dividend(day, anchor=OLD):
    return dict(source="base", day=day, date=day, signal_date=anchor, security_id=SID,
                source_symbol="TEST", event_type="dividends",
                event_status="cash_amount_and_payable_supported", cash_usd="0.50", payable_on=LAST)


def _fixture(last=False):
    old, end = (END, LAST) if last else (OLD, END)
    job = dict(day=old, end=end, keys=("A",), ready=True, links={})
    sig = dict(day=old, members={"A": dict(cusip=SID, permno=None, values=dict.fromkeys(SIGNAL_FIELDS, 0))})
    span = SESSIONS.days[3:] if last else SESSIONS.days[:4]
    d0 = span[1]
    frame = dict(start=old, day=end, span=span, nominal=[
        _nominal(d0, old, "entry"), *(_nominal(d, old) for d in span[1:])
    ], actions=[_dividend(PAY, END)] if last else [_dividend(MID)])
    following = None if last else dict(
        start=END, day=LAST, span=SESSIONS.days[3:],
        nominal=[_nominal(SHARED), _nominal(SHARED, END, "entry"), _nominal(SHARED, END)],
        actions=[_dividend(SHARED), _dividend(SHARED, END)],
    )
    return job, sig, frame, following


def _control(job, last):
    return {(job["day"], "E"): dict(
        end=job["end"], prior="STRICT", targets="1", positive="1", missing="0",
        elapsed="1" if last else "0", pending="0" if last else "1", unknown="0",
        shared="UNKNOWN" if last else "1", unresolved="0", pending_1="1", unknown_1="0",
        pending_5="1", unknown_5="0",
    )}


class RightsTests(unittest.TestCase):
    def test_positive_to_zero_excludes_only_its_rights(self):
        j, s, f, nxt = _fixture()
        fixed = {"E": dict(x=(0.1,), nav=100, prior="STRICT")}
        rows = list(audit.slices(FixtureSizes(), j, fixed, s, f, nxt, SESSIONS, _control(j, False)))
        self.assertEqual([(r["bp"], r["positive"], r["missing"]) for r in rows], [(0, 1, 0), (1, 0, 0), (100, 0, 0)])
        self.assertEqual(rows[0]["control"], "MATCH")
        self.assertEqual(rows[1]["positive_to_zero"], 1)
        self.assertEqual((rows[1]["lost_pending"], rows[1]["lost_shared"]), (1, 1))
        self.assertEqual(rows[1]["retained_count_disagreement"], 0)

    def test_retained_positive_changes_amount_without_status(self):
        j, s, f, nxt = _fixture()
        fixed = {"E": dict(x=(0.1,), nav=200, prior="STRICT")}
        base = _control(j, False)
        rows = list(audit.slices(FixtureSizes(), j, fixed, s, f, nxt, SESSIONS, base))
        self.assertEqual(rows[1]["retained_positive"], 1)
        self.assertEqual(rows[1]["reduced_positive"], 1)
        self.assertEqual(rows[1]["retained_pending_amount_changed"], 1)
        self.assertEqual(rows[1]["retained_status_changed"], 0)

    def test_missing_price_stays_unknown_at_every_stake(self):
        j, s, f, nxt = _fixture()
        f["nominal"][0]["price"] = None
        ref = _control(j, False)
        ref[(j["day"], "E")].update(
            positive="0", missing="1", pending="0", shared="0", pending_1="0", pending_5="0",
        )
        orders = {"E": dict(x=(0.1,), nav=100, prior="STRICT")}
        rows = list(audit.slices(FixtureSizes(), j, orders, s, f, nxt, SESSIONS, ref))
        self.assertTrue(all((r["positive"], r["missing"], r["pending"]) == (0, 1, 0) for r in rows))
        self.assertTrue(all(r["comparison"] == "OK" for r in rows))

    def test_right_edge_shows_unknown_shared_for_all_stakes(self):
        j, s, f, nxt = _fixture(last=True)
        orders = {"E": dict(x=(0.1,), nav=100, prior="STRICT")}
        rows = list(audit.slices(FixtureSizes(), j, orders, s, f, nxt, SESSIONS, _control(j, True)))
        self.assertTrue(all(r["shared"] == r["lost_shared"] == "UNKNOWN" for r in rows))
        self.assertEqual(rows[0]["control"], "MATCH")
        self.assertEqual((rows[0]["pending"], rows[0]["pending_1"]), (0, 1))

    def test_no_baseline_comparison_keeps_independent_size(self):
        j, s, f, nxt = _fixture()
        fixed = {"E": dict(x=(0.1,), nav=100, prior="STRICT")}
        rows = list(audit.slices(FixtureSizes(), j, fixed, s, f, nxt, SESSIONS, {}))
        self.assertEqual(rows[0]["control"], "STOP")
        self.assertEqual(rows[1]["comparison"], "STOP")
        self.assertEqual(rows[1]["positive"], 0)
        with self.assertRaisesRegex(ValueError, "NOT_MONOTONE"):
            removed_quantities({"A": 1}, {"A": 2})


if __name__ == "__main__":
    unittest.main()
