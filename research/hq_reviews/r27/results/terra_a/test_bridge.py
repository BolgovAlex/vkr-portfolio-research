"""Изолированные проверки пакета и окна, без новых рыночных сделок."""

import csv
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r27_terra_a_bridge", HERE / "bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def table(fields, rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def seal(packages, orders):
    result = []
    for package in sorted(packages):
        entries = sorted(tuple(row[name] for name in bridge.ORDER_FIELDS) for row in orders
                         if tuple(row[name] for name in bridge.ORDER_FIELDS[:3]) == package)
        payload = json.dumps([package, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        result.append(dict(zip(bridge.PACKET_FIELDS[:3], package), order_count=str(len(entries)),
                           orders_sha256=sha(payload)))
    return table(bridge.PACKET_FIELDS, result)


def order(**changes):
    value = dict(model="H", signal="2020-01-31", execution="2020-02-03",
                 security_id="CUSIP.SYNTHH", held_at_signal="10", signed_order="-2",
                 signal_mark_usd="100.01", order_limit_usd="95.01")
    value.update(changes)
    return value


def mark(**changes):
    value = dict(signal="2020-01-31", security_id="CUSIP.SYNTHH", active="1",
                 signal_at_utc="2020-01-31T23:00:00+00:00", next_session="2020-02-03",
                 mark_usd="100.01")
    value.update(changes)
    return value


def holding(**changes):
    value = dict(model="H", signal="2020-01-31", security_id="CUSIP.SYNTHH",
                 held_shares="10", mark_usd="100.01")
    value.update(changes)
    return value


def price(**changes):
    value = dict(signal="2020-01-31", date="2020-02-03", security_id="CUSIP.SYNTHH",
                 source_rows="1", source_status="conditional_nominal_vendor_close",
                 source_close_usd="100", share_factor_from_anchor="1.0", cash_failure="false",
                 basis_failure="false", unit="USD", admissible="OK",
                 admissible_close_usd="100", reason="")
    value.update(changes)
    return value


def sessions(*days, signal="2020-01-31"):
    return table(("signal", "date"), [dict(signal=signal, date=day) for day in days])


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.orders = [order()]
        self.packages = [(m, "2020-01-31", "2020-02-03") for m in ("B", "H", "M")]
        self.raw = table(bridge.ORDER_FIELDS, self.orders)
        self.manifest = seal(self.packages, self.orders)

    def prepare(self, raw=None, manifest=None, raw_sha=None, manifest_sha=None, **options):
        actual = self.raw if raw is None else raw
        packet = self.manifest if manifest is None else manifest
        return bridge.prepare(ROOT, actual, sha(actual) if raw_sha is None else raw_sha,
                              packet, sha(self.manifest) if manifest_sha is None else manifest_sha,
                              **options)

    def test_exact_legacy_mark_and_limit_byte_preservation(self):
        saved = order(model="B", held_at_signal="0", signed_order="5", signal_mark_usd="94",
                      order_limit_usd="98.70")
        source = dict(saved, signal_mark_usd="94.0")
        data = table(bridge.ORDER_FIELDS, [source])
        manifest = seal([(saved["model"], saved["signal"], saved["execution"])], [saved])
        with self.assertRaises(bridge.Stop):
            self.prepare(raw=data, manifest=manifest, manifest_sha=sha(manifest))
        with self.assertRaisesRegex(bridge.Stop, "legacy source"):
            self.prepare(raw=data, manifest=manifest, manifest_sha=sha(manifest), legacy=True)
        ready = self.prepare(raw=data, manifest=manifest, manifest_sha=sha(manifest), legacy=True,
                             trusted_legacy_sha256=(sha(data),))
        self.assertEqual(ready.orders[0]["signal_mark_usd"], "94")
        self.assertEqual(ready.orders[0]["order_limit_usd"], "98.70")
        self.assertEqual(Fraction(source["signal_mark_usd"]), Fraction(ready.orders[0]["signal_mark_usd"]))

    def test_legacy_canonicalization_is_exact_beyond_decimal_context(self):
        self.assertEqual(bridge._legacy_mark("123456789012345678901234567890.00000"),
                         "123456789012345678901234567890")
        self.assertEqual(bridge._legacy_mark("1.2345678901234567890123456789000"),
                         "1.2345678901234567890123456789")
        for value in ("", "NaN", "Infinity", "-1", "0", " 94"):
            with self.subTest(value=value), self.assertRaises(bridge.Stop):
                bridge._legacy_mark(value)

    def test_altered_orders_manifest_missing_and_duplicate_stop(self):
        with self.assertRaises(bridge.Stop):
            self.prepare(raw=self.raw + b"\n", raw_sha=sha(self.raw))
        with self.assertRaises(bridge.Stop):
            self.prepare(manifest=self.manifest + b"\n")
        for rows in ([], self.orders * 2, [dict(self.orders[0], security_id="CUSIP.OTHER")]):
            with self.subTest(rows=rows), self.assertRaises(bridge.Stop):
                self.prepare(raw=table(bridge.ORDER_FIELDS, rows))
        altered_orders = [dict(self.orders[0], signed_order="-1")]
        altered_manifest = seal(self.packages, altered_orders)
        with self.assertRaises(bridge.Stop):
            self.prepare(raw=table(bridge.ORDER_FIELDS, altered_orders), manifest=altered_manifest)

    def test_missing_and_replaced_security_report_r22_package_context(self):
        expected_key = {"model": "H", "signal": "2020-01-31", "execution": "2020-02-03"}
        for rows in ([], [dict(self.orders[0], security_id="CUSIP.OTHER")]):
            with self.subTest(rows=rows), self.assertRaises(bridge.Stop) as caught:
                self.prepare(raw=table(bridge.ORDER_FIELDS, rows))
            error = caught.exception
            self.assertEqual(error.key, expected_key)
            self.assertEqual(error.action, "verify_packet_manifest")
            self.assertIn("order commitment", error.reason)
            self.assertIn("order commitment", str(error))
            self.assertIsInstance(error, ValueError)
        invalid = [dict(self.orders[0], signed_order="not-integer")]
        with self.assertRaises(bridge.Stop) as caught:
            self.prepare(raw=table(bridge.ORDER_FIELDS, invalid))
        self.assertEqual(caught.exception.key, dict(expected_key, security_id="CUSIP.SYNTHH"))
        self.assertEqual(caught.exception.action, "verify_packet_manifest")
        self.assertIn("signed_order", caught.exception.reason)

    def test_reorder_and_empty_committed_package(self):
        second = order(model="B", security_id="CUSIP.SYNTHB", held_at_signal="0",
                       signed_order="5", signal_mark_usd="94", order_limit_usd="98.70")
        manifest = seal(self.packages, [self.orders[0], second])
        raw = table(bridge.ORDER_FIELDS, [second, self.orders[0]])
        packet = self.prepare(raw=raw, manifest=manifest, manifest_sha=sha(manifest))
        self.assertEqual(len(packet.orders), 2)
        self.assertTrue(any(row["model"] == "M" and row["order_count"] == "0" for row in packet.packets))
        packet.orders[0]["signed_order"] = "999"
        self.assertNotEqual(packet.orders[0]["signed_order"], "999")

    def test_verified_packet_cannot_be_accidentally_reassigned_or_deleted(self):
        packet = self.prepare()
        orders_before = packet.orders
        packets_before = packet.packets
        orders_copy = packet.orders
        packets_copy = packet.packets
        orders_copy[0]["signed_order"] = "999"
        packets_copy[0]["orders_sha256"] = "0" * 64
        self.assertEqual(packet.orders, orders_before)
        self.assertEqual(packet.packets, packets_before)
        replacements = {"_orders": (), "_packets": (), "_engine": None,
                        "orders_sha256": "0" * 64, "manifest_sha256": "0" * 64,
                        "legacy": True, "_sealed": False}
        for field, value in replacements.items():
            with self.subTest(field=field), self.assertRaisesRegex(bridge.Stop, "immutable"):
                setattr(packet, field, value)
            with self.subTest(delete=field), self.assertRaisesRegex(bridge.Stop, "immutable"):
                delattr(packet, field)
        self.assertEqual(packet.orders, orders_before)
        self.assertEqual(packet.packets, packets_before)

    def test_legacy_prefix_filter_requires_matching_manifest(self):
        later = order(signal="2020-02-28", execution="2020-03-02")
        raw = table(bridge.ORDER_FIELDS, self.orders + [later])
        with self.assertRaises(bridge.Stop):
            self.prepare(raw=raw, signal_filter="2020-01-31")
        packet = self.prepare(raw=raw, legacy=True, signal_filter="2020-01-31",
                              trusted_legacy_sha256=(sha(raw),))
        self.assertEqual(len(packet.orders), 1)
        with self.assertRaises(bridge.Stop):
            self.prepare(raw=raw, legacy=True, signal_filter="2020-02-28",
                         trusted_legacy_sha256=(sha(raw),))

    def test_engine_sha_and_packet_constructor_are_guarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / bridge.R26_ENGINE
            path.parent.mkdir(parents=True)
            path.write_text("# altered\n", encoding="utf-8")
            with self.assertRaisesRegex(bridge.Stop, "R26 engine"):
                bridge.prepare(tmp, self.raw, sha(self.raw), self.manifest, sha(self.manifest))
        with self.assertRaises(bridge.Stop):
            bridge.VerifiedPacket(None, None, [], [], "", "", False)


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.orders = [order()]
        package = ("H", "2020-01-31", "2020-02-03")
        raw = table(bridge.ORDER_FIELDS, self.orders)
        manifest = seal([package], self.orders)
        self.packet = bridge.prepare(ROOT, raw, sha(raw), manifest, sha(manifest))
        self.session = sessions("2020-02-03", "2020-02-04")
        self.prices = table(bridge.PRICE_REQUIRED, [price()])

    def window(self, session=None, data=None, signal="2020-01-31", session_sha=None, price_sha=None):
        calendar = self.session if session is None else session
        prices = self.prices if data is None else data
        return bridge.open_window(self.packet, signal, calendar,
                                  sha(calendar) if session_sha is None else session_sha,
                                  prices, sha(prices) if price_sha is None else price_sha)

    def test_signed_sell_and_exact_commission(self):
        window = self.window()
        self.assertEqual(window.quote("2020-02-03", "CUSIP.SYNTHH")["value_usd"], Fraction(100))
        result = window.fills([holding()], [mark()], inventory_complete=True, mark_verified=True)
        self.assertEqual((result[0]["status"], result[0]["archived_fill"]), ("FULL", -2))
        self.assertEqual(result[0]["commission_usd"], Fraction(3, 50))
        self.assertEqual(window.fills([holding()], [mark()])[0]["status"], "UNKNOWN")

    def test_unknown_price_or_missing_position_is_not_zero_fill(self):
        window = self.window(data=table(bridge.PRICE_REQUIRED, []))
        result = window.fills([holding()], [mark()], inventory_complete=True, mark_verified=True)
        self.assertEqual((result[0]["status"], result[0]["archived_fill"]), ("UNKNOWN", ""))
        self.assertEqual(result[0]["action"], "execute_order")
        self.assertIn("SOURCE_ROW_MISSING", result[0]["reason"])
        window = self.window()
        result = window.fills([], [mark()], inventory_complete=True, mark_verified=True)
        self.assertEqual((result[0]["status"], result[0]["archived_fill"]), ("UNKNOWN", ""))

    def test_daily_prices_are_separate_and_missing_is_not_forward_filled(self):
        calendar = sessions("2020-02-03", "2020-02-04", "2020-02-05")
        first = price(date="2020-02-03", source_close_usd="100", admissible_close_usd="100")
        second = price(date="2020-02-04", source_close_usd="101.25", admissible_close_usd="101.25")
        data = table(bridge.PRICE_REQUIRED, [first, second])
        window = self.window(session=calendar, data=data)
        quote_first = window.quote("2020-02-03", "CUSIP.SYNTHH")
        quote_second = window.quote("2020-02-04", "CUSIP.SYNTHH")
        quote_missing = window.quote("2020-02-05", "CUSIP.SYNTHH")
        self.assertEqual((quote_first["status"], quote_first["value_usd"]), ("OK", Fraction(100)))
        self.assertEqual((quote_second["status"], quote_second["value_usd"]), ("OK", Fraction(405, 4)))
        self.assertEqual((quote_missing["status"], quote_missing["value_usd"]), ("UNKNOWN", None))

    def test_signal_session_and_sha_guards(self):
        with self.assertRaises(bridge.Stop):
            self.window(signal="2020-02-28")
        with self.assertRaises(bridge.Stop):
            self.window(session_sha="0" * 64)
        with self.assertRaises(bridge.Stop):
            self.window(price_sha="0" * 64)
        with self.assertRaises(bridge.Stop):
            self.window(session=sessions("2020-02-04"))
        with self.assertRaises(bridge.Stop):
            self.window(session=sessions("2020-02-03", "2020-02-03"))
        with self.assertRaises(bridge.Stop):
            self.window().quote("2020-02-05", "CUSIP.SYNTHH")
        with self.assertRaises(bridge.Stop):
            self.window().fills([holding(signal="2020-02-28")], [mark()])
        with self.assertRaises(bridge.Stop):
            bridge.open_window(None, "2020-01-31", self.session, sha(self.session),
                               self.prices, sha(self.prices))

    def test_calendar_quote_and_execution_report_known_keys_and_actions(self):
        with self.assertRaises(bridge.Stop) as caught:
            self.window(session=sessions())
        self.assertEqual(caught.exception.key["signal"], "2020-01-31")
        self.assertEqual(caught.exception.key["execution"], "2020-02-03")
        self.assertEqual(caught.exception.action, "open_window_calendar")
        self.assertIn("sessions missing", caught.exception.reason)
        with self.assertRaises(bridge.Stop) as caught:
            self.window().quote("2020-02-05", "CUSIP.SYNTHH")
        self.assertEqual(caught.exception.key, {"signal": "2020-01-31", "date": "2020-02-05",
                                                "security_id": "CUSIP.SYNTHH"})
        self.assertEqual(caught.exception.action, "quote_price")
        self.assertEqual(self.window(data=table(bridge.PRICE_REQUIRED, [])).quote(
            "2020-02-03", "CUSIP.SYNTHH")["action"], "quote_price")
        oversell = order(held_at_signal="1", signed_order="-2")
        package = ("H", "2020-01-31", "2020-02-03")
        raw = table(bridge.ORDER_FIELDS, [oversell])
        manifest = seal([package], [oversell])
        packet = bridge.prepare(ROOT, raw, sha(raw), manifest, sha(manifest))
        window = bridge.open_window(packet, "2020-01-31", self.session, sha(self.session),
                                    self.prices, sha(self.prices))
        with self.assertRaises(bridge.Stop) as caught:
            window.fills([holding(held_shares="1")], [mark()],
                         inventory_complete=True, mark_verified=True)
        self.assertEqual(caught.exception.key, {"model": "H", "signal": "2020-01-31",
                                                "execution": "2020-02-03", "security_id": "CUSIP.SYNTHH"})
        self.assertEqual(caught.exception.action, "execute_order")
        self.assertIn("oversells", caught.exception.reason)

    def test_duplicate_prices_and_positions_stop(self):
        with self.assertRaises(bridge.Stop):
            self.window(data=table(bridge.PRICE_REQUIRED, [price(), price()]))
        with self.assertRaises(bridge.Stop):
            self.window().fills([holding(), holding()], [mark()])
        with self.assertRaises(bridge.Stop):
            self.window().fills([holding()], [mark(), mark()])

    def test_expected_empty_package_without_submissions(self):
        package = ("M", "2020-01-31", "2020-02-03")
        raw = table(bridge.ORDER_FIELDS, [])
        manifest = seal([package], [])
        packet = bridge.prepare(ROOT, raw, sha(raw), manifest, sha(manifest))
        window = bridge.open_window(packet, "2020-01-31", self.session, sha(self.session),
                                    self.prices, sha(self.prices))
        self.assertEqual(window.fills([], []), [])

    def test_prefix_does_not_consume_future_price_fields(self):
        earlier = order(signal="2019-12-31", execution="2020-01-02")
        package = ("H", "2019-12-31", "2020-01-02")
        raw = table(bridge.ORDER_FIELDS, [earlier])
        manifest = seal([package], [earlier])
        packet = bridge.prepare(ROOT, raw, sha(raw), manifest, sha(manifest))
        calendar = sessions("2020-01-02", signal="2019-12-31")
        past = price(signal="2019-12-31", date="2020-01-02")
        future = price()
        a = table(bridge.PRICE_REQUIRED, [past, future])
        b = table(bridge.PRICE_REQUIRED, [past, dict(future, source_close_usd="not-a-price")])
        one = bridge.open_window(packet, "2019-12-31", calendar, sha(calendar), a, sha(a))
        two = bridge.open_window(packet, "2019-12-31", calendar, sha(calendar), b, sha(b))
        self.assertEqual(one.quote("2020-01-02", "CUSIP.SYNTHH"),
                         two.quote("2020-01-02", "CUSIP.SYNTHH"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
