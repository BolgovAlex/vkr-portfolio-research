import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129.results.sol_3.api import SessionCalendar
from r131 import feed
from r131.results.sol_3.api import claims, evaluate
from r131.results.sol_3.audit import MONEY, _publish, month, stopped, summarize, weights
from r131.results.sol_3.run import _collect


OLD = "2021-10-29"
ENTRY = "2021-11-01"
MID = "2021-11-10"
GAP = "2021-11-12"
END = "2021-11-30"
SHARED = "2021-12-01"
PAY = "2021-12-02"
LATE = "2021-12-06"
LAST = "2021-12-31"
SID = "CUSIP.ZZ0000001"
OTHER = "CUSIP.ZZ0000002"
SIGNAL_FIELDS = (
    "momentum_21", "momentum_63", "momentum_126", "momentum_252", "volatility_21_annualized",
    "volatility_63_annualized", "drawdown_252", "rsi_14", "relative_volume_20",
    "parkinson_21_annualized", "atr_14_pct",
)
SESSIONS = SessionCalendar((
    OLD, ENTRY, MID, GAP, END, SHARED, PAY, "2021-12-03", LATE, "2021-12-07", LAST,
))


def _job(day=OLD, end=END, keys=("A",), links=None):
    return dict(day=day, end=end, keys=keys, links=links or {}, ready=bool(keys))


def _signal(day=OLD, ids=None):
    ids = ids if ids is not None else {"A": SID}
    return dict(day=day, members={
        ticker: dict(cusip=sid, permno=None, values=dict.fromkeys(SIGNAL_FIELDS, 0))
        for ticker, sid in ids.items()
    })


def _nominal(day, anchor=OLD, kind="path", sid=SID, **extra):
    return dict(anchor=anchor, date=day, kind=kind, security_id=sid, factor="1",
                quote="conditional_nominal_vendor_close", price="50",
                basis_failure=False, cash_failure=False) | extra


def _dividend(day, payable, *, anchor=OLD, sid=SID, rate="0.50", **extra):
    return dict(source="base", day=day, date=day, signal_date=anchor, security_id=sid,
                source_symbol="TEST" if sid == SID else "OTHER_TEST", event_type="dividends",
                event_status="cash_amount_and_payable_supported", cash_usd=rate,
                payable_on=payable) | extra


def _frames(ids=(SID,)):
    before = SESSIONS.days[:5]
    after = SESSIONS.days[4:]
    first = dict(start=OLD, day=END, span=before, actions=[], nominal=[
        row for sid in ids for row in (
            _nominal(ENTRY, kind="entry", sid=sid),
            *[_nominal(d, sid=sid) for d in before[1:]],
        )
    ])
    following = dict(start=END, day=LAST, span=after, actions=[], nominal=[
        row for sid in ids for row in (
            _nominal(SHARED, sid=sid),
            _nominal(SHARED, END, "entry", sid=sid),
            *[_nominal(d, END, sid=sid) for d in after[1:]],
        )
    ])
    return first, following


class ClaimsTests(unittest.TestCase):
    def test_return_fields_and_delays_preserve_zero_and_unknown(self):
        x, y = _frames((SID, OTHER))
        x["actions"] = [_dividend(ENTRY, END), _dividend(MID, END, rate="0"),
                        _dividend(END, END, rate=None), _dividend(MID, None, sid=OTHER)]
        s, j = _signal(ids={"A": SID, "B": OTHER}), _job(keys=("A", "B"))
        sizes = {"A": 10, "B": 4}
        before = deepcopy((s, j, sizes, x, y))
        result = claims(j, s, sizes, x, y, SESSIONS)
        self.assertEqual((s, j, sizes, x, y), before)
        self.assertEqual(result, dict(missing=0, positive=2, elapsed=2, pending=0, unknown=1,
                                     shared=0, unresolved=2, pending_1=2, pending_5=2,
                                     unknown_1=1, unknown_5=1))
        _, _, records, _ = evaluate(j, s, sizes, x, y, SESSIONS)
        self.assertCountEqual([r.amount for r in records], [0, None, 2])

    def test_split_units_and_gap_only_block_dependent_amounts(self):
        x, y = _frames()
        x["actions"] = [
            _dividend(MID, None, event_type="splits", split_ratio="2", event_status="quantity_split_with_document"),
            _dividend(GAP, PAY, rate="0.25"), _dividend(END, PAY, rate="0.25"),
        ]
        x["nominal"] = [r | {"factor": "2"} if r["date"] >= MID else r for r in x["nominal"]]
        y["nominal"][0]["factor"] = "2"
        _, detail, records, _ = evaluate(_job(), _signal(), {"A": 3}, x, y, SESSIONS)
        self.assertEqual(detail["unit_unknown_paths"], 0)
        self.assertEqual([r.amount for r in records], [Fraction(3, 2)] * 2)
        x["nominal"] = [r for r in x["nominal"] if r["date"] != END]
        result, detail, records, _ = evaluate(_job(), _signal(), {"A": 3}, x, y, SESSIONS)
        self.assertEqual(result["unresolved"], 1)
        self.assertEqual(detail["session_gap_paths"], 1)
        self.assertEqual([r.amount for r in records], [Fraction(3, 2), None])

    def test_right_edge_preserves_pending_without_fabricated_date(self):
        _, y = _frames()
        y["actions"] = [_dividend(PAY, None, anchor=END, payable_on_outside=True),
                        _dividend(LATE, LAST, anchor=END)]
        j, s = _job(END, LAST), _signal(END)
        result = claims(j, s, {"A": 1}, y, None, SESSIONS)
        self.assertEqual([result[k] for k in ("elapsed", "pending", "pending_1", "pending_5", "shared")],
                         [1, 1, 2, 2, 0])
        row, values = month(j, s, {"A": Fraction(1, 10)}, y, None, None, SESSIONS)
        self.assertEqual(row["shared"], "UNKNOWN")
        self.assertEqual((row["censored_0"], row["censored_1"], row["censored_5"]), (1, 2, 2))
        self.assertEqual(values["dropped_prior_pending_0"], {})

    def test_complete_absence_of_price_and_cash_month(self):
        x, y = _frames()
        x["nominal"][0]["price"] = None
        x["actions"] = [_dividend(MID, PAY)]
        next_job = _job(END, LAST)
        row, values = month(_job(), _signal(), {"A": Fraction(1, 10)}, x, next_job, y, SESSIONS)
        self.assertEqual((row["status"], row["missing"], row["positive"], row["amount_known"]),
                         ("UNKNOWN_QUANTITY", 1, 0, 0))
        self.assertTrue(all(not v for v in values.values()))
        cash, _ = month(_job(keys=()), _signal(), {"A": Fraction(0)}, x, next_job, y, SESSIONS)
        self.assertEqual((cash["status"], cash["missing"], cash["pending"]), ("EMPTY_E", 0, 0))

    def test_links_keep_renamed_and_show_right_before_exit(self):
        x, y = _frames((SID, OTHER))
        x["actions"] = [_dividend(MID, LATE), _dividend(MID, LATE, sid=OTHER)]
        y["actions"] = [_dividend(SHARED, LATE), _dividend(SHARED, LATE, anchor=END),
                        _dividend(SHARED, LATE, sid=OTHER)]
        j, s = _job(keys=("A", "B")), _signal(ids={"A": SID, "B": OTHER})
        next_job = _job(END, LAST, ("RENAMED", "B"), {"RENAMED": "A"})
        w = {"A": Fraction(1, 10), "B": Fraction(1, 10)}
        row, values = month(j, s, w, x, next_job, y, SESSIONS)
        self.assertEqual((row["shared"], row["linked_shared_new"], row["unlinked_shared_new"]), (2, 1, 1))
        self.assertEqual((row["common_linked_pending_0"], row["dropped_prior_pending_0"]), (1, 1))
        self.assertEqual(sum(values["dropped_prior_pending_0"].values()), 100)
        y["actions"].append(_dividend(PAY, LAST, anchor=END, rate="9999"))
        y["nominal"] = [r for r in y["nominal"] if r["date"] != PAY]
        self.assertEqual(month(j, s, w, x, next_job, y, SESSIONS), (row, values))
        no_new_entry = deepcopy(y)
        no_new_entry["nominal"] = [r for r in y["nominal"] if r["date"] == SHARED and r["anchor"] == OLD]
        no_new_entry["actions"] = [e for e in y["actions"] if e["day"] == SHARED]
        actual, _ = month(j, s, w, x, next_job, no_new_entry, SESSIONS)
        self.assertEqual(actual["dropped_prior_pending_0"], 1)
        totals = summarize([row], [values])
        self.assertEqual(totals["drop"]["0"]["share_removed_pct"], "50.0")
        self.assertIsNone(totals["drop"]["0"]["mean_known_pending_removed_usd"])

    def test_conflicting_links_and_wrong_quantity_keys_stop(self):
        x, y = _frames()
        wrong = _job(END, LAST, ("N", "M"), {"N": "A", "M": "A"})
        with self.assertRaisesRegex(ValueError, "NONUNIQUE"):
            month(_job(), _signal(), {"A": Fraction(1, 10)}, x, wrong, y, SESSIONS)
        with self.assertRaisesRegex(ValueError, "QUANTITY_KEYS"):
            claims(_job(), _signal(), {"B": 1}, x, y, SESSIONS)
        with self.assertRaisesRegex(ValueError, "DATE_MISMATCH"):
            claims(_job(), _signal(END), {"A": 1}, x, y, SESSIONS)


class MeasurementTests(unittest.TestCase):
    def test_equal_empty_start_uses_decimal_fraction(self):
        ids = {f"T{i}": f"CUSIP.ZZ{i:07d}" for i in range(8)}
        j, s = _job(keys=tuple(ids)), _signal(ids=ids | {"CASH_UNUSED": None})
        portfolio = weights(j, s, feed.equal)
        x = feed.equal(8, (0.0,) * 8, 0.0)
        self.assertEqual(tuple(portfolio[key] for key in ids), tuple(Fraction(str(float(v))) for v in x))
        self.assertEqual(portfolio["CASH_UNUSED"], 0)

    def test_suppression_catches_difference_and_keeps_observed_zero(self):
        broad = {(OLD, f"TEST{i}", MID): Fraction(5) for i in range(8)}
        columns = {name: dict(broad) for name in MONEY}
        columns["delay_5"][OLD, "TEST0", MID] += 1
        columns["dropped_prior_pending_0"] = {(OLD, "TEST0", MID): Fraction(0)}
        result = _publish(columns, dict.fromkeys(MONEY, 1))
        self.assertEqual(result["delay_1"], 40)
        self.assertIsNone(result["delay_5"])
        self.assertEqual(result["dropped_prior_pending_0"], 0)

    def test_selection_before_each_frame_and_stop_does_not_skip_the_next_slice(self):
        x, y = _frames()
        fixed = set()

        class FixtureFeed:
            LAST = "2021-11-30"
            END = "2021-12-31"

            def jobs(self, root, **kwargs):
                yield from (_job(), _job(day=END, end="2021-12-31"))

            def signals(self, root, **kwargs):
                yield from (_signal(), _signal(END))

            def accounts(self, root, **kwargs):
                for frame in (x, y):
                    if frame["start"] not in fixed:
                        raise AssertionError("FRAME_BEFORE_SELECTION")
                    yield frame

            def equal(self, *args):
                return (0.1,)

        def fixed_weights(job, signal, equal):
            fixed.add(job["day"])
            return weights(job, signal, equal)

        def fail_first(job, *args):
            if job["day"] == OLD:
                raise ValueError("SYNTHETIC_STOP")
            return month(job, *args)

        rows, _, errors = _collect(
            FixtureFeed(), None, [(OLD, END), (END, LAST)], SESSIONS, fixed_weights, fail_first, stopped
        )
        self.assertEqual([row["status"] for row in rows], ["STOP", "NO_OBSERVED_CASH_RIGHT"])
        self.assertEqual(errors, [{"signal": OLD, "reason": "ACCOUNT_OR_RIGHTS/SYNTHETIC_STOP"}])


if __name__ == "__main__":
    unittest.main()
