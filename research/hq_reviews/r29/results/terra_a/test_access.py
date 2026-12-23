"""Изолированные проверки доступа к одной сессии и сохранения UNKNOWN"""

import csv
import hashlib
import io
import json
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import access
import prices


SLOTS_SHA = "02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3"
SESSIONS_SHA = "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b"
CONDITIONS_SHA = "650b0cfc9d6a4dacbe08ea37fd2012bf1a9b2a6754ffbe508e0101f46f9d2672"
DATASET_SHA = {"nominal": "45c348c1651ff076880ac4691ba68d822b84a5d6ec6e9d552e7bd6a6bac46a9b",
               "zero": "a41ee23207e82cf6fe39016f43b89132c0d7ac2c27ec19092cb01afd0c3fd465"}
SECURITY = "CUSIP.018802108"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def table(fields, rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def row_order(slot, security=SECURITY, held="0", signed="10", mark="54.72", limit="57.45"):
    return dict(model=slot["model"], signal=slot["signal"], execution=slot["execution"],
                security_id=security, held_at_signal=held, signed_order=signed,
                signal_mark_usd=mark, order_limit_usd=limit)


def order_files(bridge, packages, orders):
    manifest = []
    for key in sorted(packages):
        entries = sorted(tuple(row[name] for name in bridge.ORDER_FIELDS) for row in orders
                         if tuple(row[name] for name in bridge.ORDER_FIELDS[:3]) == key)
        raw = json.dumps([key, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        manifest.append(dict(zip(bridge.PACKET_FIELDS[:3], key), order_count=str(len(entries)), orders_sha256=sha(raw)))
    return table(bridge.ORDER_FIELDS, orders), table(bridge.PACKET_FIELDS, manifest)


def state_file(slot, holdings):
    return table(access.HOLDINGS_FIELDS, [dict(model=slot["model"], signal=slot["signal"],
                                               security_id=security, held_shares=count)
                                          for security, count in holdings])


def state_pin(slot, raw):
    return access.holdings_commitment(slot["path"], slot["model"], slot["signal"], "1", sha(raw))


class AccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slots_raw = (ROOT / "research/hq_reviews/r29/inputs/slots.csv").read_bytes()
        cls.sessions = (ROOT / "research/hq_reviews/r25/inputs/sessions.csv").read_bytes()
        cls.conditions = (ROOT / "research/hq_reviews/r27/inputs/conditions.csv").read_bytes()
        assert (sha(cls.slots_raw), sha(cls.sessions), sha(cls.conditions)) == (SLOTS_SHA, SESSIONS_SHA, CONDITIONS_SHA)
        cls.slots = list(csv.DictReader(io.StringIO(cls.slots_raw.decode())))
        cls.datasets = {path: prices.build(ROOT, path, trusted_marks_sha256=prices.MARKS_SHA256,
                                           trusted_closes_sha256=prices.CLOSES_SHA256)
                        for path in ("nominal", "zero")}
        for path, data in cls.datasets.items():
            assert data.receipt["commitment_sha256"] == DATASET_SHA[path]
        cls.clients = {path: cls.make_access(path) for path in cls.datasets}
        cls.bridge = cls.clients["nominal"]._quote.bridge(ROOT)

    @classmethod
    def make_access(cls, path, *, dataset_sha=None, slots=None, slots_sha=None,
                    sessions=None, sessions_sha=None, conditions=None, conditions_sha=None):
        return access.Access(ROOT, cls.datasets[path], dataset_sha or DATASET_SHA[path],
                             cls.slots_raw if slots is None else slots,
                             SLOTS_SHA if slots_sha is None else slots_sha,
                             cls.sessions if sessions is None else sessions,
                             SESSIONS_SHA if sessions_sha is None else sessions_sha,
                             cls.conditions if conditions is None else conditions,
                             CONDITIONS_SHA if conditions_sha is None else conditions_sha)

    def slot(self, path="nominal", model="H", signal="2019-12-31"):
        return next(dict(row) for row in self.slots if (row["path"], row["model"], row["signal"]) == (path, model, signal))

    def prepared(self, slot, orders, client=None):
        client = client or self.clients[slot["path"]]
        package = (slot["model"], slot["signal"], slot["execution"])
        order_raw, packets = order_files(self.bridge, [package], orders)
        return client.prepare(slot, order_raw, sha(order_raw), packets, sha(packets))

    def day(self, slot, orders, day=None):
        client = self.clients[slot["path"]]
        return client.open_day(self.prepared(slot, orders, client), day or slot["execution"])

    def test_signal_before_prepare_day_only_after_prepare(self):
        slot = self.slot()
        client = self.clients["nominal"]
        mark = client.mark(slot, SECURITY)
        self.assertEqual((mark["mark_usd"], mark["status"], mark["authorization"]),
                         ("54.72", "CONDITIONAL", "NOT_GRANTED"))
        with self.assertRaises(access.Stop):
            client.open_day(object(), slot["execution"])
        reader = self.day(slot, [row_order(slot)])
        self.assertEqual(reader.quote(SECURITY)["value_usd"], Fraction("53.63"))
        self.assertEqual(reader.quote(SECURITY)["authorization"], "NOT_GRANTED")
        self.assertEqual(reader._window.quote("2020-01-03", SECURITY)["reason"], "SOURCE_ROW_MISSING")
        with self.assertRaises(TypeError):
            reader.quote("2020-01-03", SECURITY)
        with self.assertRaises(access.Stop):
            client.open_day(self.prepared(slot, []), "2020-02-03")
        with self.assertRaises(access.Stop):
            reader._day = "2020-01-03"

    def test_schedule_slots_match_calendar_and_remain_not_granted(self):
        self.assertEqual(len(self.slots), 72)
        for slot in self.slots:
            mark = self.clients[slot["path"]].mark(slot, "CUSIP.SYNTHETIC")
            self.assertEqual((mark["authorization"], mark["status"]), ("NOT_GRANTED", "UNKNOWN"))

    def test_close_integrity_is_checked_after_packet_and_before_selection(self):
        slot = self.slot()
        original = self.datasets["nominal"]
        # Подмена изолирована в искусственном тесте, доверенный хеш не меняется
        forged = prices.Dataset(prices._TOKEN, "nominal", original.marks_bytes,
                                original.closes_bytes + b"\n", original.receipt, original.coverage)
        client = access.Access(ROOT, forged, DATASET_SHA["nominal"], self.slots_raw, SLOTS_SHA,
                               self.sessions, SESSIONS_SHA, self.conditions, CONDITIONS_SHA)
        with patch.object(access, "_day_prices", side_effect=AssertionError("premature price read")):
            self.assertEqual(client.mark(slot, SECURITY)["status"], "CONDITIONAL")
            prepared = self.prepared(slot, [row_order(slot)], client)
            with self.assertRaises(access.Stop) as caught:
                client.open_day(prepared, slot["execution"])
            self.assertEqual(caught.exception.action, "verify_dataset_closes")

    def test_fixed_bytes_commitments_and_slot_cannot_be_substituted(self):
        slot = self.slot()
        for kwargs in ({"dataset_sha": "0" * 64}, {"slots_sha": "0" * 64},
                       {"sessions_sha": "0" * 64}, {"conditions_sha": "0" * 64}):
            with self.subTest(kwargs=kwargs), self.assertRaises(access.Stop):
                self.make_access("nominal", **kwargs)
        client = self.clients["nominal"]
        for change in ({"execution": "2020-01-03"}, {"model": "M"}, {"signal": "2020-01-31"},
                       {"path": "zero"}, {"authorization": "GRANTED"}, {"new": "column"}):
            with self.subTest(change=change), self.assertRaises(access.Stop):
                client.mark(dict(slot, **change), SECURITY)
        missing = dict(slot)
        del missing["method"]
        with self.assertRaises(access.Stop):
            client.mark(missing, SECURITY)
        duplicate = table(access.SLOT_FIELDS, self.slots + [self.slots[0]])
        with self.assertRaises(access.Stop):
            self.make_access("nominal", slots=duplicate, slots_sha=sha(duplicate))
        altered = self.sessions.replace(b"2019-12-31,2020-01-03", b"2019-12-31,2020-01-02", 1)
        with self.assertRaises(access.Stop):
            self.make_access("nominal", sessions=altered, sessions_sha=sha(altered))

    def test_prepare_sha_full_composition_one_book_and_signal(self):
        slot = self.slot()
        client = self.clients["nominal"]
        order = row_order(slot)
        package = (slot["model"], slot["signal"], slot["execution"])
        raw, manifest = order_files(self.bridge, [package], [order])
        for order_hash, packet_hash in (("0" * 64, sha(manifest)), (sha(raw), "0" * 64)):
            with self.subTest(order_hash=order_hash), self.assertRaises(access.Stop):
                client.prepare(slot, raw, order_hash, manifest, packet_hash)
        for altered in (table(self.bridge.ORDER_FIELDS, []), table(self.bridge.ORDER_FIELDS, [order, order])):
            with self.subTest(size=len(altered)), self.assertRaises(access.Stop):
                client.prepare(slot, altered, sha(altered), manifest, sha(manifest))
        extra = ("B", slot["signal"], slot["execution"])
        raw, manifest = order_files(self.bridge, [package, extra], [])
        with self.assertRaises(access.Stop):
            client.prepare(slot, raw, sha(raw), manifest, sha(manifest))
        other_slot = self.slot(model="B")
        with self.assertRaises(access.Stop):
            client.prepare(other_slot, raw, sha(raw), manifest, sha(manifest))
        other = self.slot(signal="2020-01-31")
        with self.assertRaises(access.Stop):
            self.prepared(slot, [row_order(other)])

    def test_paths_stay_separate_even_with_identical_price_bytes(self):
        nominal, zero = self.datasets["nominal"], self.datasets["zero"]
        self.assertEqual((nominal.marks_bytes, nominal.closes_bytes), (zero.marks_bytes, zero.closes_bytes))
        self.assertNotEqual(DATASET_SHA["nominal"], DATASET_SHA["zero"])
        nslot, zslot = self.slot(), self.slot(path="zero")
        nclient, zclient = self.clients["nominal"], self.clients["zero"]
        with self.assertRaises(access.Stop):
            zclient.mark(nslot, SECURITY)
        packet = self.prepared(nslot, [row_order(nslot)])
        with self.assertRaises(access.Stop):
            zclient.open_day(packet, zslot["execution"])
        zday = self.day(zslot, [row_order(zslot)])
        # Независимые искусственные составы имеют одинаковые значения
        nominal_source = [{"security_id": SECURITY, "held_shares": "0"}]
        zero_source = [{"security_id": SECURITY, "held_shares": "0"}]
        nominal_raw = state_file(nslot, [(row["security_id"], row["held_shares"]) for row in nominal_source])
        zero_raw = state_file(zslot, [(row["security_id"], row["held_shares"]) for row in zero_source])
        self.assertEqual(nominal_source, zero_source)
        self.assertEqual(nominal_raw, zero_raw)
        with self.assertRaises(access.Stop):
            zday.fills(zero_raw, sha(zero_raw), state_pin(nslot, nominal_raw))
        self.assertEqual(zday.fills(zero_raw, sha(zero_raw), state_pin(zslot, zero_raw))[0]["path"], "zero")

    def test_holdings_hash_completeness_rows_and_missing_are_distinct(self):
        slot = self.slot()
        day = self.day(slot, [row_order(slot)])
        raw = state_file(slot, [(SECURITY, "0")])
        for expected, commitment in (("0" * 64, state_pin(slot, raw)), (sha(raw), "0" * 64)):
            with self.subTest(expected=expected), self.assertRaises(access.Stop):
                day.fills(raw, expected, commitment)
        for rows in ([{"model": "B", "signal": slot["signal"], "security_id": SECURITY, "held_shares": "0"}],
                     [{"model": "H", "signal": "2020-01-31", "security_id": SECURITY, "held_shares": "0"}],
                     [{"model": "H", "signal": slot["signal"], "security_id": SECURITY, "held_shares": "-1"}],
                     [{"model": "H", "signal": slot["signal"], "security_id": SECURITY, "held_shares": "0"}] * 2):
            altered = table(access.HOLDINGS_FIELDS, rows)
            with self.subTest(rows=rows), self.assertRaises(access.Stop):
                day.fills(altered, sha(altered), state_pin(slot, altered))
        empty = state_file(slot, [])
        outcome = day.fills(empty, sha(empty), state_pin(slot, empty))[0]
        self.assertEqual(outcome["status"], "UNKNOWN")
        self.assertIn("HOLDING_MISSING", outcome["reason"])
        unknown = state_file(slot, [(SECURITY, "")])
        outcome = day.fills(unknown, sha(unknown), state_pin(slot, unknown))[0]
        self.assertEqual(outcome["status"], "UNKNOWN")
        self.assertIn("HOLDING_MISSING", outcome["reason"])
        with self.assertRaises(access.Stop):
            access.holdings_commitment("nominal", "H", slot["signal"], "0", sha(raw))
        second = self.day(slot, [row_order(slot)], "2020-01-03")
        with self.assertRaises(access.Stop):
            second.fills(raw, sha(raw), state_pin(slot, raw))

    def test_synthetic_buy_sell_commission_and_sign(self):
        slot = self.slot()
        buy = row_order(slot)
        raw = state_file(slot, [(SECURITY, "0")])
        result = self.day(slot, [buy]).fills(raw, sha(raw), state_pin(slot, raw))[0]
        self.assertEqual((result["status"], result["archived_fill"], result["fill_price_usd"], result["commission_usd"]),
                         ("FULL", 10, Fraction("53.63"), Fraction(16089, 100000)))
        self.assertEqual((result["authorization"], result["scope"]), ("NOT_GRANTED", "FIXED_PACKET_CONDITIONAL"))
        sell = row_order(slot, held="10", signed="-10", limit="51.99")
        raw = state_file(slot, [(SECURITY, "10")])
        result = self.day(slot, [sell]).fills(raw, sha(raw), state_pin(slot, raw))[0]
        self.assertEqual((result["status"], result["archived_fill"], result["commission_usd"]),
                         ("FULL", -10, Fraction(16089, 100000)))
        contradictory = state_file(slot, [(SECURITY, "9")])
        with self.assertRaises(access.Stop):
            self.day(slot, [sell]).fills(contradictory, sha(contradictory), state_pin(slot, contradictory))

    def test_synthetic_fixed_packet_scope_does_not_assert_archive_origin(self):
        slot = self.slot()
        # Заявка и остаток созданы только для искусственной проверки интерфейса
        synthetic_order = row_order(slot, held="0", signed="2")
        synthetic_holdings = state_file(slot, [(SECURITY, "0")])
        result = self.day(slot, [synthetic_order]).fills(
            synthetic_holdings, sha(synthetic_holdings), state_pin(slot, synthetic_holdings))[0]
        self.assertEqual(result["scope"], "FIXED_PACKET_CONDITIONAL")
        self.assertEqual(result["authorization"], "NOT_GRANTED")
        self.assertNotIn("SAVED", result["scope"])

    def test_active_inactive_and_pfe_unknown(self):
        slot = self.slot(signal="2020-01-31")
        inactive = "CUSIP.025537101"
        self.assertEqual((self.clients["nominal"].mark(slot, inactive)["active"],
                          self.clients["nominal"].mark(slot, inactive)["mark_usd"]), ("0", "104.22"))
        sell = row_order(slot, security=inactive, held="1", signed="-1", mark="104.22", limit="99.01")
        raw = state_file(slot, [(inactive, "1")])
        self.assertEqual(self.day(slot, [sell]).fills(raw, sha(raw), state_pin(slot, raw))[0]["status"], "FULL")
        buy = row_order(slot, security=inactive, held="0", signed="1", mark="104.22", limit="109.43")
        raw = state_file(slot, [(inactive, "0")])
        with self.assertRaises(access.Stop):
            self.day(slot, [buy]).fills(raw, sha(raw), state_pin(slot, raw))
        pfe = "CUSIP.717081103"
        slot = self.slot(signal="2020-11-30")
        mark = self.clients["nominal"].mark(slot, pfe)
        self.assertEqual((mark["status"], mark["mark_usd"]), ("UNKNOWN", ""))
        sell = row_order(slot, security=pfe, held="1", signed="-1", mark="32", limit="30.40")
        raw = state_file(slot, [(pfe, "1")])
        day = self.day(slot, [sell])
        quote = day.quote(pfe)
        self.assertEqual((quote["status"], quote["value_usd"], quote["reason"]), ("UNKNOWN", None, "SOURCE_MISSING"))
        result = day.fills(raw, sha(raw), state_pin(slot, raw))[0]
        self.assertEqual((result["status"], result["archived_fill"]), ("UNKNOWN", ""))
        self.assertIn("PRICE_SOURCE:SOURCE_MISSING", result["reason"])
        missing = self.clients["nominal"].mark(slot, "CUSIP.NO_SUCH_SECURITY")
        self.assertEqual((missing["status"], missing["mark_usd"], missing["reason"]), ("UNKNOWN", "", "SOURCE_MARK_MISSING"))

    def test_cash_failure_stays_unknown_and_empty_packet_works(self):
        slot = self.slot(signal="2020-02-28")
        day = self.day(slot, [], day="2020-03-13")
        quote = day.quote("CUSIP.233331107")
        self.assertEqual((quote["status"], quote["value_usd"], quote["reason"]), ("UNKNOWN", None, "CASH_FAILURE"))
        first = self.day(slot, [])
        raw = state_file(slot, [])
        self.assertEqual(first.fills(raw, sha(raw), state_pin(slot, raw)), [])

    def test_stop_contains_key_action_and_reason(self):
        slot = self.slot()
        with self.assertRaises(access.Stop) as caught:
            self.clients["nominal"].mark(dict(slot, model="M"), SECURITY)
        error = caught.exception
        self.assertEqual(error.key["signal"], slot["signal"])
        self.assertEqual(error.action, "verify_slot")
        self.assertTrue(error.reason)
        day = self.day(slot, [row_order(slot)])
        with self.assertRaises(access.Stop) as caught:
            day.fills(b"broken", "0" * 64, "0" * 64)
        self.assertEqual(caught.exception.key["model"], "H")
        self.assertEqual(caught.exception.action, "verify_holdings")
        invalid = b"wrong,header\na,b\n"
        with self.assertRaises(access.Stop) as caught:
            day.fills(invalid, sha(invalid), state_pin(slot, invalid))
        self.assertEqual(caught.exception.key["signal"], slot["signal"])
        self.assertEqual(caught.exception.action, "read_holdings")


if __name__ == "__main__":
    unittest.main()
