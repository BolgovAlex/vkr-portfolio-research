import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129.results.sol_3.api import SessionCalendar
from r133.results.sol_3.api import PUBLIC_FIELDS, _claims, claims
from r133.results.sol_3.audit import make_row


OLD = "2021-10-29"
ENTRY = "2021-11-01"
MID = "2021-11-15"
GAP = "2021-11-16"
END = "2021-11-30"
SHARED = "2021-12-01"
PAY = "2021-12-02"
LATE = "2021-12-06"
LAST = "2021-12-31"
SID = "CUSIP.ZZ0000001"
SESSIONS = SessionCalendar((OLD, ENTRY, MID, GAP, END, SHARED, PAY, "2021-12-03", LATE, LAST))


def _n(d, anchor=OLD, kind="path", **extra):
    return dict(date=d, anchor=anchor, kind=kind, security_id=SID,
                quote="conditional_nominal_vendor_close", price="50", factor="1",
                basis_failure=False, cash_failure=False) | extra


def _d(d, payable, *, anchor=OLD, rate="0.50", **extra):
    return dict(source="base", day=d, date=d, signal_date=anchor, security_id=SID, source_symbol="TEST",
                event_type="dividends", event_status="cash_amount_and_payable_supported",
                cash_usd=rate, payable_on=payable) | extra


def _fixture(last=False):
    old, end = (END, LAST) if last else (OLD, END)
    span = SESSIONS.days[4:] if last else SESSIONS.days[:5]
    signal = dict(day=old, members={"A": dict(cusip=SID)})
    job = dict(day=old, end=end, keys=("A",))
    frame = dict(start=old, day=end, span=span, actions=[], nominal=[
        _n(span[1], old, "entry"), *(_n(d, old) for d in span[1:])
    ])
    following = None if last else dict(
        start=END, day=LAST, span=SESSIONS.days[4:],
        nominal=[_n(SHARED), _n(SHARED, END, "entry"), _n(SHARED, END)], actions=[],
    )
    return job, signal, {"quantities": {"A": 10}}, frame, following


class ClaimsTests(unittest.TestCase):
    def test_public_contract_json_and_separate_known_amount_and_deadline(self):
        j, s, q, f, nxt = _fixture()
        f["actions"] = [_d(ENTRY, END), _d(MID, "2021-12-04", rate="0"), _d(GAP, PAY, rate=None)]
        nxt["actions"] = [_d(SHARED, PAY), _d(SHARED, PAY, anchor=END)]
        before = deepcopy((j, s, q, f, nxt))
        with patch("r133.results.sol_3.api._sessions", return_value=SESSIONS):
            res = claims(j, s, q, f, nxt)
        self.assertEqual((j, s, q, f, nxt), before)
        self.assertEqual(tuple(res["public"]), PUBLIC_FIELDS)
        self.assertEqual(res["public"], dict(positive=1, missing=0, elapsed=0, pending=2,
                                             unknown=0, shared=1, unresolved=1))
        old, uncertain = res["private"]["rights_to_close"]
        common, = res["private"]["shared_rights"]
        self.assertEqual((old["amount_usd"], old["payable_on"], old["first_planned_session"]),
                         ("0", "2021-12-04", LATE))
        self.assertEqual((uncertain["amount_usd"], uncertain["first_planned_session"]), (None, PAY))
        self.assertEqual((common["amount_usd"], common["plan_status"]), ("5", "PENDING"))
        self.assertEqual((common["received_usd"], common["spendable_usd"]), (None, None))
        self.assertNotIn(SID, json.dumps(res["public"], allow_nan=False))
        self.assertEqual(json.loads(json.dumps(res, allow_nan=False)), res)

    def test_split_rebases_close_amount_and_later_loss_keeps_it(self):
        j, s, q, f, nxt = _fixture()
        f["actions"] = [
            _d(MID, None, event_type="splits", split_ratio="2", event_status="quantity_split_with_document"),
            _d(GAP, PAY, rate="0.25"),
        ]
        f["nominal"] = [r | {"factor": "2"} if r["date"] >= MID else r for r in f["nominal"]]
        nxt["nominal"] = []
        res = _claims(j, s, q, f, nxt, SESSIONS)
        self.assertEqual(res["private"]["rights_to_close"][0]["amount_usd"], "5")
        self.assertEqual(res["public"]["unresolved"], 1)

    def test_gap_blocks_current_amount_and_preserves_prior_amount(self):
        j, s, q, f, nxt = _fixture()
        f["actions"] = [_d(MID, PAY), _d(GAP, PAY), _d(END, PAY)]
        f["nominal"] = [r for r in f["nominal"] if r["date"] != GAP]
        res = _claims(j, s, q, f, nxt, SESSIONS)
        records = res["private"]["rights_to_close"]
        self.assertEqual([r["amount_usd"] for r in records], ["5", None, None])
        self.assertEqual([r["first_planned_session"] for r in records], [PAY] * 3)

    def test_shared_conflict_and_no_later_rows(self):
        j, s, q, f, nxt = _fixture()
        nxt["actions"] = [_d(SHARED, PAY), _d(SHARED, PAY, anchor=END, rate="0.25")]
        before = _claims(j, s, q, f, nxt, SESSIONS)
        row, = before["private"]["shared_rights"]
        self.assertEqual((row["amount_usd"], row["first_planned_session"], row["amount_reason"]),
                         (None, None, "ANCHOR_EVENT_CONFLICT"))
        nxt["actions"].append(_d(PAY, LAST, anchor=END, rate="999"))
        nxt["nominal"].append(_n(PAY, END, factor="999"))
        self.assertEqual(_claims(j, s, q, f, nxt, SESSIONS), before)

    def test_shared_same_day_unit_order_keeps_only_known_term(self):
        j, s, q, f, nxt = _fixture()
        nxt["actions"] = [_d(SHARED, PAY),
                          _d(SHARED, None, event_type="splits", split_ratio="2",
                             event_status="quantity_split_with_document")]
        nxt["nominal"][0]["factor"] = "2"
        row, = _claims(j, s, q, f, nxt, SESSIONS)["private"]["shared_rights"]
        self.assertEqual((row["amount_usd"], row["amount_reason"], row["first_planned_session"]),
                         (None, "SHARED_UNIT_OR_ORDER_UNKNOWN", PAY))

    def test_confirmed_shared_correction_and_overlay_set_one_plan(self):
        j, s, q, f, nxt = _fixture()
        nxt["actions"] = [
            _d(SHARED, PAY), _d(SHARED, PAY, anchor=END),
            _d(SHARED, LATE, rate="0.60", source="correction"),
            dict(source="overlay", day=SHARED, date=SHARED, security_id=SID,
                 symbol="TEST", pay_date=LATE, amount_usd="0.60"),
        ]
        result = _claims(j, s, q, f, nxt, SESSIONS)
        row, = result["private"]["shared_rights"]
        self.assertEqual(result["public"]["shared"], 1)
        self.assertEqual((row["amount_usd"], row["payable_on"], row["first_planned_session"]),
                         ("6", LATE, LATE))

    def test_missing_nominal_keeps_quantity_unknown(self):
        j, s, q, f, nxt = _fixture()
        q["quantities"]["A"] = None
        f["actions"] = [_d(MID, PAY)]
        result = _claims(j, s, q, f, nxt, SESSIONS)
        self.assertEqual((result["public"]["missing"], result["public"]["positive"]), (1, 0))
        self.assertEqual(result["private"]["rights_to_close"], [])
        self.assertEqual(result["private"]["missing_quantities"][0]["quantity"], None)

    def test_last_evaluation_has_no_shared_session(self):
        j, s, q, f, nxt = _fixture(last=True)
        f["actions"] = [_d(PAY, None, anchor=END, payable_on_outside=True)]
        res = _claims(j, s, q, f, nxt, SESSIONS)
        self.assertEqual(res["public"]["pending"], 1)
        self.assertIsNone(res["public"]["shared"])
        self.assertIsNone(res["private"]["shared_rights"])
        row, = res["private"]["rights_to_close"]
        self.assertEqual((row["term_reason"], row["plan_status"], row["plan_status_at_shared_close"]),
                         ("TERM_OUTSIDE_WINDOW", "PENDING", "UNKNOWN"))

    def test_known_prices_with_incomplete_cash_calendar_stay_distinct(self):
        j, s, q, f, nxt = _fixture()
        f["actions"] = [_d(MID, PAY, rate=None)]
        proof = dict(day=OLD, book="H", end=END, prior="STRICT", targets="1", positive="1", missing="0",
                     elapsed="0", pending="1", unknown="0", shared="0", unresolved="1")
        with patch("r133.results.sol_3.api._sessions", return_value=SESSIONS):
            row = make_row(j, "H", dict(x=(0.1,), prior="STRICT"), s, q, f, nxt, proof)
        self.assertEqual((row["price_complete"], row["price_complete_incomplete_visible"]), (1, 1))
        self.assertEqual(row["close_amount_unknown_term_known"], 1)
        self.assertNotIn(SID, json.dumps(row, allow_nan=False))
        self.assertNotIn("private", row)


if __name__ == "__main__":
    unittest.main()
