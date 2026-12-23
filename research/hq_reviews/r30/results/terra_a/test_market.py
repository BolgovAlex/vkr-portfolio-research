"""Проверки независимой фиксации подачи до цены и границы одной сессии"""

import csv
import hashlib
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import market


def load_access():
    path = ROOT / "research/hq_reviews/r29/results/terra_a/access.py"
    spec = importlib.util.spec_from_file_location("r30_test_r29_access", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


access = load_access()
SLOTS_SHA = "02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3"
SESSIONS_SHA = "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b"
CONDITIONS_SHA = "650b0cfc9d6a4dacbe08ea37fd2012bf1a9b2a6754ffbe508e0101f46f9d2672"
DATASET_SHA = {"nominal": "45c348c1651ff076880ac4691ba68d822b84a5d6ec6e9d552e7bd6a6bac46a9b",
               "zero": "a41ee23207e82cf6fe39016f43b89132c0d7ac2c27ec19092cb01afd0c3fd465"}
DECISION = "a" * 64
SECURITY = "CUSIP.018802108"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def table(fields, rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def orders_and_packets(slot, orders):
    key = [slot[name] for name in ("model", "signal", "execution")]
    entries = sorted(tuple(row[name] for name in market.ORDER_FIELDS) for row in orders)
    digest = sha(json.dumps([key, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii"))
    packet = dict(zip(market.PACKET_FIELDS, key + [str(len(entries)), digest]))
    return table(market.ORDER_FIELDS, orders), table(market.PACKET_FIELDS, [packet])


def submission(slot, orders, packets, holdings, decision=DECISION):
    orders_sha, packets_sha, holdings_sha = map(sha, (orders, packets, holdings))
    document = {"slot": slot, "decision_sha256": decision, "orders_sha256": orders_sha,
                "packets_sha256": packets_sha, "holdings_sha256": holdings_sha,
                "packet_commitment": access.packet_commitment(slot["path"], slot["model"], slot["signal"],
                                                               slot["execution"], orders_sha, packets_sha),
                "holdings_commitment": access.holdings_commitment(slot["path"], slot["model"], slot["signal"],
                                                                   "1", holdings_sha)}
    return encode(document)


def encode(document):
    return json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def order(slot, security=SECURITY, held="0", signed="10"):
    return dict(model=slot["model"], signal=slot["signal"], execution=slot["execution"],
                security_id=security, held_at_signal=held, signed_order=signed,
                signal_mark_usd="54.72", order_limit_usd="57.45")


def holding(slot, security=SECURITY, quantity="0"):
    return dict(model=slot["model"], signal=slot["signal"], security_id=security, held_shares=quantity)


class ReaderProxy:
    def __init__(self, reader):
        self.reader = reader
        self.prepare_calls = 0
        self.marks = []
        self.dates = []
        self.events = []

    def prepare(self, *args):
        self.prepare_calls += 1
        self.events.append("prepare")
        return self.reader.prepare(*args)

    def mark(self, slot, security_id):
        self.marks.append(security_id)
        self.events.append("mark")
        return self.reader.mark(slot, security_id)

    def open_day(self, prepared, date):
        self.dates.append(date)
        self.events.append("open_day")
        return self.reader.open_day(prepared, date)


class MarketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slots_raw = (ROOT / "research/hq_reviews/r29/inputs/slots.csv").read_bytes()
        cls.sessions = (ROOT / "research/hq_reviews/r25/inputs/sessions.csv").read_bytes()
        cls.conditions = (ROOT / "research/hq_reviews/r27/inputs/conditions.csv").read_bytes()
        cls.slots = list(csv.DictReader(io.StringIO(cls.slots_raw.decode("utf-8"))))
        cls.clients = {}
        for path in ("nominal", "zero"):
            dataset = access.prices.build(ROOT, path, trusted_marks_sha256=access.prices.MARKS_SHA256,
                                           trusted_closes_sha256=access.prices.CLOSES_SHA256)
            cls.clients[path] = access.Access(ROOT, dataset, DATASET_SHA[path], cls.slots_raw, SLOTS_SHA,
                                               cls.sessions, SESSIONS_SHA, cls.conditions, CONDITIONS_SHA)

    def slot(self, path="nominal", signal="2019-12-31"):
        return next(dict(row) for row in self.slots if row["model"] == "H" and row["path"] == path
                    and row["signal"] == signal)

    def files(self, slot=None, orders=None, holdings=None):
        slot = slot or self.slot()
        orders = [order(slot)] if orders is None else orders
        holdings = [holding(slot)] if holdings is None else holdings
        order_bytes, packet_bytes = orders_and_packets(slot, orders)
        holding_bytes = table(market.HOLDING_FIELDS, holdings)
        doc = submission(slot, order_bytes, packet_bytes, holding_bytes)
        return doc, order_bytes, packet_bytes, holding_bytes

    def prepare(self, slot, files):
        doc, orders, packets, holdings = files
        return market.prepare(self.clients[slot["path"]], slot, DECISION, doc, sha(doc), orders, packets, holdings)

    def test_r29_one_date_session_and_fills(self):
        slot = self.slot()
        opener = self.prepare(slot, self.files(slot))
        self.assertTrue(callable(opener))
        session = opener(slot["execution"])
        quote = session.quote(SECURITY)
        self.assertEqual((quote["path"], quote["authorization"]), ("nominal", "NOT_GRANTED"))
        fill, = session.fills()
        self.assertIn(fill["status"], ("FULL", "REJECT", "UNKNOWN"))
        self.assertEqual((fill["path"], fill["authorization"]), ("nominal", "NOT_GRANTED"))
        later = opener("2020-01-03")
        self.assertEqual(later.quote(SECURITY)["date"], "2020-01-03")
        with self.assertRaises(access.Stop):
            later.fills()
        with self.assertRaises(access.Stop):
            opener("2020-02-03")
        with self.assertRaises(market.Stop):
            session._holdings = b"forged"

    def test_expected_doc_sha_decision_and_slot_before_reader(self):
        slot = self.slot()
        doc, orders, packets, holdings = self.files(slot)
        reader = self.clients["nominal"]
        other = self.slot("zero")
        cases = ((slot, DECISION, doc, "0" * 64), (slot, "b" * 64, doc, sha(doc)),
                 (other, DECISION, doc, sha(doc)))
        with patch.object(access.Access, "prepare", side_effect=AssertionError("reader prematurely called")):
            for expected_slot, decision, raw, expected in cases:
                with self.subTest(expected_slot=expected_slot["path"], decision=decision), self.assertRaises(market.Stop):
                    market.prepare(reader, expected_slot, decision, raw, expected, orders, packets, holdings)

    def test_noncanonical_invalid_extra_and_duplicate_json_rejected(self):
        slot = self.slot()
        doc, orders, packets, holdings = self.files(slot)
        decoded = json.loads(doc)
        invalid = [doc + b"\n", encode(dict(decoded, extra="x")),
                   doc[:-1] + b',"decision_sha256":"' + DECISION.encode() + b'"}',
                   b"{}", b"\xff"]
        with patch.object(access.Access, "prepare", side_effect=AssertionError("reader prematurely called")):
            for raw in invalid:
                with self.subTest(raw=raw[:16]), self.assertRaises(market.Stop):
                    market.prepare(self.clients["nominal"], slot, DECISION, raw, sha(raw), orders, packets, holdings)

    def test_all_three_files_checked_before_reader_and_price(self):
        slot = self.slot()
        doc, orders, packets, holdings = self.files(slot)
        fixtures = ((orders + b"x", packets, holdings), (orders, packets + b"x", holdings),
                    (orders, packets, holdings + b"x"))
        with patch.object(access.Access, "prepare", side_effect=AssertionError("reader prematurely called")), \
             patch.object(access.Access, "open_day", side_effect=AssertionError("price prematurely opened")):
            for values in fixtures:
                with self.subTest(values=tuple(len(x) for x in values)), self.assertRaises(market.Stop):
                    market.prepare(self.clients["nominal"], slot, DECISION, doc, sha(doc), *values)

    def test_proxy_proves_rejected_inputs_cannot_open_prices(self):
        slot = self.slot()
        zero = self.slot("zero")
        doc, orders, packets, holdings = self.files(slot)
        for expected_slot, changed_holdings in ((slot, holdings + b"x"), (zero, holdings)):
            proxy = ReaderProxy(self.clients[expected_slot["path"]])
            with self.subTest(path=expected_slot["path"]), self.assertRaises(market.Stop):
                market.prepare(proxy, expected_slot, DECISION, doc, sha(doc), orders, packets, changed_holdings)
            self.assertEqual((proxy.prepare_calls, proxy.marks, proxy.dates), (0, [], []))
        proxy = ReaderProxy(self.clients["nominal"])
        opener = market.prepare(proxy, slot, DECISION, doc, sha(doc), orders, packets, holdings)
        self.assertEqual((proxy.prepare_calls, proxy.marks, proxy.dates), (1, [SECURITY], []))
        self.assertEqual(proxy.events, ["prepare", "mark"])
        opener("2020-01-03")
        self.assertEqual(proxy.dates, ["2020-01-03"])
        self.assertEqual(proxy.events, ["prepare", "mark", "open_day"])

    def test_known_order_contradictions_stop_before_daily_price(self):
        slot = self.slot()
        initial = order(slot)
        cases = [
            ("bad_limit", dict(initial, order_limit_usd="60.00"), holding(slot)),
            ("bad_held_with_unknown_position", dict(initial, held_at_signal="garbage"),
             holding(slot, quantity="")),
            ("bad_signal_mark_with_consistent_limit", dict(initial, signal_mark_usd="54.00",
                                                             order_limit_usd="56.70"), holding(slot)),
            ("known_oversell", dict(initial, signed_order="-1", order_limit_usd="51.99"), holding(slot)),
            ("known_position_mismatch", dict(initial, held_at_signal="1"), holding(slot)),
            ("nonpositive_mark", dict(initial, signal_mark_usd="0", order_limit_usd="0"), holding(slot)),
        ]
        for label, bad_order, position in cases:
            proxy = ReaderProxy(self.clients["nominal"])
            doc, orders, packets, holdings = self.files(slot, orders=[bad_order], holdings=[position])
            with self.subTest(case=label), self.assertRaises(market.Stop) as caught:
                market.prepare(proxy, slot, DECISION, doc, sha(doc), orders, packets, holdings)
            self.assertEqual(caught.exception.action, "verify_known_order")
            self.assertEqual(caught.exception.key["security_id"], SECURITY)
            self.assertEqual(proxy.events, ["prepare", "mark"])
            self.assertEqual(proxy.dates, [])

    def test_integral_decimal_held_is_valid_under_r26_rules(self):
        slot = self.slot()
        row = dict(order(slot), held_at_signal="0.00")
        files = self.files(slot, orders=[row])
        session = self.prepare(slot, files)(slot["execution"])
        self.assertIn(session.fills()[0]["status"], ("FULL", "REJECT", "UNKNOWN"))

    def test_signal_mark_from_other_context_cannot_open_prices(self):
        slot = self.slot()
        doc, orders, packets, holdings = self.files(slot)
        for field, altered in (("path", "zero"), ("model", "B"), ("signal", "2020-01-31"),
                               ("execution", "2020-02-03"), ("security_id", "CUSIP.FORGED"),
                               ("authorization", "GRANTED"), ("status", "OK")):
            class AlteredMark(ReaderProxy):
                def mark(self, selected_slot, security_id):
                    result = super().mark(selected_slot, security_id)
                    result[field] = altered
                    return result

            proxy = AlteredMark(self.clients["nominal"])
            with self.subTest(field=field), self.assertRaises(market.Stop) as caught:
                market.prepare(proxy, slot, DECISION, doc, sha(doc), orders, packets, holdings)
            self.assertEqual(caught.exception.action, "verify_signal_mark")
            self.assertEqual(proxy.events, ["prepare", "mark"])

    def test_r26_source_pin_is_checked_before_reading_prices(self):
        slot = self.slot()
        doc, orders, packets, holdings = self.files(slot)
        proxy = ReaderProxy(self.clients["nominal"])
        with patch.object(market, "ENGINE_SHA256", "0" * 64), self.assertRaises(market.Stop) as caught:
            market.prepare(proxy, slot, DECISION, doc, sha(doc), orders, packets, holdings)
        self.assertEqual(caught.exception.action, "verify_engine")
        self.assertEqual(proxy.events, [])

    def test_packet_and_holdings_commitment_are_path_specific(self):
        """FIXED_PACKET: отдельный искусственный контроль равных байтов, не решение zero"""
        nominal = self.slot()
        zero = self.slot("zero")
        doc, orders, packets, holdings = self.files(nominal)
        source = json.loads(doc)
        for field in ("packet_commitment", "holdings_commitment"):
            zero_doc = json.loads(submission(zero, orders, packets, holdings))
            zero_doc[field] = source[field]
            forged = encode(zero_doc)
            with self.subTest(field=field), self.assertRaises(market.Stop) as caught:
                market.prepare(self.clients["zero"], zero, DECISION, forged, sha(forged), orders, packets, holdings)
            self.assertEqual(caught.exception.action, "verify_" + field)
        zero_doc = submission(zero, orders, packets, holdings)
        self.assertTrue(callable(market.prepare(self.clients["zero"], zero, DECISION, zero_doc, sha(zero_doc),
                                                orders, packets, holdings)))

    def test_holdings_sort_keys_completeness_and_contradiction_before_price(self):
        slot = self.slot()
        correct = holding(slot)
        extra = holding(slot, "CUSIP.999999999")
        cases = [[extra, correct], [correct, correct], [dict(correct, model="B")],
                 [dict(correct, held_shares="-1")], [dict(correct, held_shares="1")],
                 [extra]]
        with patch.object(access.Access, "open_day", side_effect=AssertionError("price prematurely opened")):
            for value in cases:
                with self.subTest(value=value), self.assertRaises(market.Stop):
                    self.prepare(slot, self.files(slot, holdings=value))

    def test_unknown_holding_is_not_zero_or_granted(self):
        slot = self.slot()
        files = self.files(slot, holdings=[holding(slot, quantity="")])
        fill, = self.prepare(slot, files)(slot["execution"]).fills()
        self.assertEqual(fill["status"], "UNKNOWN")
        self.assertIn("HOLDING_MISSING", fill["reason"])
        self.assertEqual(fill["authorization"], "NOT_GRANTED")

    def test_empty_packet_requires_valid_full_manifest(self):
        slot = self.slot()
        files = self.files(slot, orders=[], holdings=[])
        session = self.prepare(slot, files)(slot["execution"])
        self.assertEqual(session.fills(), [])
        doc, orders, packets, holdings = files
        rows = list(csv.DictReader(io.StringIO(packets.decode())))
        rows[0]["order_count"] = "1"
        bad_packets = table(market.PACKET_FIELDS, rows)
        bad_doc = submission(slot, orders, bad_packets, holdings)
        with self.assertRaises(ValueError):
            self.prepare(slot, (bad_doc, orders, bad_packets, holdings))

    def test_pfe_first_session_keeps_unknown(self):
        slot = self.slot(signal="2020-11-30")
        files = self.files(slot, orders=[], holdings=[])
        quote = self.prepare(slot, files)("2020-12-01").quote("CUSIP.717081103")
        self.assertEqual((quote["status"], quote["authorization"]), ("UNKNOWN", "NOT_GRANTED"))

    def test_unknown_pfe_mark_and_quote_do_not_become_a_fill(self):
        slot = self.slot(signal="2020-11-30")
        security = "CUSIP.717081103"
        hypothetical = dict(order(slot, security=security, held="1", signed="-1"), order_limit_usd="51.99")
        files = self.files(slot, orders=[hypothetical], holdings=[holding(slot, security=security, quantity="1")])
        proxy = ReaderProxy(self.clients["nominal"])
        doc, orders, packets, holdings = files
        opener = market.prepare(proxy, slot, DECISION, doc, sha(doc), orders, packets, holdings)
        self.assertEqual(proxy.events, ["prepare", "mark"])
        fill, = opener(slot["execution"]).fills()
        self.assertEqual((fill["status"], fill["authorization"]), ("UNKNOWN", "NOT_GRANTED"))
        self.assertIn("SIGNAL_MARK_MISSING", fill["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
