"""Проверки подготовки запроса на искусственных строках"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r47.results.sol_4.inputs import RIGHTS, TICKETS, Stop, universe_sha256
from research.hq_reviews.r47.results.sol_4.request import DATE, REQUEST_FIELDS, SCOPE, SIGNAL, prepare_request


def ticket(sid, *, model="H", held="0", change="0", target="0"):
    return dict(model=model, signal=SIGNAL, security_id=sid, account_sha256=model + "A",
                queue_sha256=model + "Q", targets_sha256=model + "T", held=held, change=change,
                target=target, submission="STOP")


def right(sid, *, model="H", origin="2020-02-07", amount="0"):
    row = {k: v for k, v in ticket(sid, model=model).items() if k not in ("held", "change", "target", "submission")}
    return dict(row, origin=origin, amount_usd=amount, actual_credit="UNKNOWN", actual_available="UNKNOWN")


def frame(*ids):
    return dict(signal=SIGNAL, date=DATE, scope=SCOPE, universe_count=str(len(ids)),
                universe_sha256=universe_sha256(ids))


class RequestTest(unittest.TestCase):
    def test_all_tickets_and_rights_form_one_request_per_issue(self):
        tickets = [ticket("ID.HOLD", held="4"), ticket("ID.SOLD", held="6", change="-6"),
                   ticket("ID.BUY", model="M", change="3"), ticket("ID.IDLE", target="9")]
        rights = [right("ID.BUY", model="M", amount="1.25"), right("ID.OLD", model="M"), right("ID.OLD")]
        meta = frame("ID.OLD", "ID.BUY", "ID.HOLD", "ID.IDLE", "ID.SOLD")
        entries = prepare_request(tickets, rights, meta)
        self.assertEqual(entries, prepare_request(reversed(tickets), reversed(rights), meta))
        by_id = {row["security_id"]: row for row in entries}
        self.assertEqual(list(by_id), ["ID.BUY", "ID.HOLD", "ID.IDLE", "ID.OLD", "ID.SOLD"])
        self.assertEqual([row["security_id"] for row in entries if row["need_price"] == "YES"],
                         ["ID.BUY", "ID.HOLD", "ID.SOLD"])
        self.assertEqual(by_id["ID.OLD"]["old_right_count"], 2)
        self.assertEqual(by_id["ID.OLD"]["zero_right_count"], 2)
        self.assertEqual(by_id["ID.OLD"]["rights_models"], "H|M")
        self.assertEqual(by_id["ID.OLD"]["decision_source"], "")
        self.assertEqual(by_id["ID.BUY"]["decision_source"], TICKETS)
        self.assertEqual(by_id["ID.BUY"]["rights_source"], RIGHTS)
        for row in entries:
            self.assertEqual(set(row), set(REQUEST_FIELDS))
            self.assertEqual((row["need_events"], row["market_requests"], row["submission"]), ("YES", 0, "STOP"))
            self.assertTrue(all(row[k] == "UNKNOWN" for k in
                                ("price_status", "events_status", "actual_credit", "actual_available")))

    def test_frame_keeps_label_and_checks_identity_hash(self):
        with self.assertRaises(Stop):
            prepare_request([ticket("OTHER")], [], frame("ID"))
        with self.assertRaises(Stop):
            prepare_request([ticket("ID")], [], frame("ID") | {"date": "2020-02-28"})

    def test_unknown_quantity_is_not_zero(self):
        with self.assertRaises(Stop):
            prepare_request([ticket("ID", held="UNKNOWN")], [], frame("ID"))

    def test_rights_need_exact_amount_and_matching_book(self):
        tickets = [ticket("ID")]
        for errors in ({"queue_sha256": "other"}, {"amount_usd": "UNKNOWN"}, {"actual_credit": "CONFIRMED"}):
            with self.subTest(errors=errors), self.assertRaises(Stop):
                prepare_request(tickets, [right("ID") | errors], frame("ID"))

    def test_duplicate_source_rows_stop(self):
        item = ticket("ID")
        old = right("ID")
        with self.assertRaises(Stop):
            prepare_request([item, item], [old], frame("ID"))
        with self.assertRaises(Stop):
            prepare_request([item], [old, old], frame("ID"))


if __name__ == "__main__":
    unittest.main()
