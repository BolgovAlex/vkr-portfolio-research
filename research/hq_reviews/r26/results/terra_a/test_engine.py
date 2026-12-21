"""Искусственные тесты R26 Terra A, без рыночных данных и оптимизатора."""

import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from fractions import Fraction


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r26_terra_a_engine", HERE / "engine.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


def row(**changes):
    value = dict(signal="2020-01-31", date="2020-02-03", security_id="CUSIP.TEST",
                 source_rows="1", source_status="conditional_nominal_vendor_close",
                 source_close_usd="100", share_factor_from_anchor="1.0", cash_failure="false",
                 basis_failure="false", unit="USD", admissible="OK",
                 admissible_close_usd="100", reason="")
    value.update(changes)
    return value


def order(**changes):
    value = dict(model="H", signal="2020-01-31", execution="2020-02-03",
                 security_id="CUSIP.TEST", held_at_signal="10", signed_order="5",
                 signal_mark_usd="100.01", order_limit_usd="105.01")
    value.update(changes)
    return value


def holding(**changes):
    value = dict(model="H", signal="2020-01-31", security_id="CUSIP.TEST",
                 held_shares="10", mark_usd="100.01")
    value.update(changes)
    return value


def mark(**changes):
    value = dict(signal="2020-01-31", security_id="CUSIP.TEST", active="1",
                 signal_at_utc="2020-01-31T23:00:00+00:00", next_session="2020-02-03",
                 source_next_session="2020-02-03", mark_usd="100.01", admission="CONDITIONAL",
                 nominal_mark_admitted="1", mark_status="conditional_nominal_close")
    value.update(changes)
    return value


def get_quote(value=None, **changes):
    value = row(**changes) if value is None else value
    return engine.PriceBook([value]).quote(value["signal"], value["date"], value["security_id"])


def manifest(packages, orders):
    """Синтетическая опись фиксируется отдельно до проверки заявки."""
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=engine.PACKET_FIELDS, lineterminator="\n")
    writer.writeheader()
    for package in sorted(packages):
        entries = sorted(tuple(o[k] for k in engine.ORDER_FIELDS) for o in orders
                         if tuple(o[k] for k in engine.ORDER_FIELDS[:3]) == package)
        raw = json.dumps([package, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        writer.writerow(dict(zip(engine.PACKET_FIELDS[:3], package), order_count=str(len(entries)),
                             orders_sha256=hashlib.sha256(raw).hexdigest()))
    return out.getvalue().encode()


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.orders = [order(), order(model="B", security_id="CUSIP.OTHER")]
        self.packages = [(m, "2020-01-31", "2020-02-03") for m in ("B", "H", "M")]
        self.manifest = manifest(self.packages, self.orders)
        self.sha = hashlib.sha256(self.manifest).hexdigest()

    def verify(self, manifest_bytes=None, sha=None, orders=None, root=ROOT):
        return engine.verify_packets(root, self.manifest if manifest_bytes is None else manifest_bytes,
                                     self.sha if sha is None else sha,
                                     self.orders if orders is None else orders)

    def test_order_independent_and_expected_empty_package(self):
        self.assertTrue(self.verify(orders=list(reversed(self.orders))))
        self.assertTrue(self.verify())

    def test_mutated_manifest_even_with_matching_mutated_orders(self):
        altered = manifest(self.packages[:-1], self.orders)
        with self.assertRaises(engine.Stop):
            self.verify(manifest_bytes=altered)

    def test_altered_deleted_duplicate_or_extra_order(self):
        variants = [self.orders[:-1], [self.orders[0], self.orders[0]],
                    [dict(self.orders[0], signed_order="4"), self.orders[1]],
                    self.orders + [order(model="M", security_id="CUSIP.EXTRA")]]
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(engine.Stop):
                self.verify(orders=variant)

    def test_unsupported_model_in_manifest_and_orders_stops(self):
        bad_orders = [order(model="X")]
        bad_manifest = manifest([("X", "2020-01-31", "2020-02-03")], bad_orders)
        with self.assertRaises(engine.Stop):
            self.verify(manifest_bytes=bad_manifest, sha=hashlib.sha256(bad_manifest).hexdigest(),
                        orders=bad_orders)

    def test_sha_and_verifier_are_separate_trust_inputs(self):
        with self.assertRaises(engine.Stop):
            self.verify(sha="0" * 64)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "research/hq_reviews/r22/packets.py"
            path.parent.mkdir(parents=True)
            path.write_text("# altered verifier\n", encoding="utf-8")
            with self.assertRaises(engine.Stop):
                self.verify(root=tmp)


class PriceTests(unittest.TestCase):
    def test_ok_is_exact_and_unknown_and_missing_do_not_become_zero(self):
        ok = get_quote(source_close_usd="100.005", admissible_close_usd="100.005")
        self.assertEqual(ok["value_usd"], Fraction(20001, 200))
        self.assertEqual(ok["status"], "OK")
        self.assertIsNone(ok["candidate_usd"])
        missing = engine.PriceBook([]).quote("2020-01-31", "2020-02-03", "CUSIP.TEST")
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIsNone(missing["value_usd"])

    def test_cash_failure_confirmation_is_exact_separate_and_never_promoted(self):
        source = row(admissible="UNKNOWN", admissible_close_usd="", cash_failure="true",
                     reason="CASH_FAILURE")
        book = engine.PriceBook([source])
        key = (source["signal"], source["date"], source["security_id"])
        evidence = dict(zip(engine.KEY, key), status="CONFIRMED", evidence_id="doc#1",
                        source_sha256="a" * 64)
        trusted_digest = engine.confirmation_digest(evidence)
        for changes, trusted in [({}, ()), ({"signal": "2020-01-30"}, (trusted_digest,)),
                                 ({"date": "2020-02-04"}, (trusted_digest,)),
                                 ({"security_id": "CUSIP.OTHER"}, (trusted_digest,)),
                                 ({"status": "CANDIDATE"}, (trusted_digest,)),
                                 ({"status": "EX_DATE_CONFLICT"}, (trusted_digest,)),
                                 ({"evidence_id": ""}, (trusted_digest,)),
                                 ({"evidence_id": "different"}, (trusted_digest,)),
                                 ({"source_sha256": "b" * 64}, (trusted_digest,))]:
            proof = dict(evidence, **changes)
            with self.subTest(proof=proof, trusted=trusted):
                quote = book.quote(*key, confirmation=proof, trusted_evidence_hashes=trusted)
                self.assertEqual(quote["status"], "UNKNOWN")
                self.assertIsNone(quote["value_usd"])
                self.assertIsNone(quote["candidate_usd"])
        # Доверенный digest другого выпуска нельзя переназначить текущему ключу
        other = dict(evidence, security_id="CUSIP.OTHER")
        quote = book.quote(*key, confirmation=evidence,
                           trusted_evidence_hashes=(engine.confirmation_digest(other),))
        self.assertIsNone(quote["candidate_usd"])
        quote = book.quote(*key, confirmation=evidence, trusted_evidence_hashes=(trusted_digest,))
        self.assertEqual(quote["status"], "UNKNOWN")
        self.assertIsNone(quote["value_usd"])
        self.assertEqual(quote["candidate_usd"], Fraction(100))
        outcome = engine.execute_order(order(), holding(), mark(), "2020-02-03", quote,
                                       inventory_complete=True)
        self.assertEqual(outcome["status"], "UNKNOWN")
        self.assertEqual(outcome["archived_fill"], "")

    def test_duplicate_incomplete_invalid_or_contradictory_rows_stop(self):
        base = row()
        bad = [dict(base, source_close_usd="NaN"), dict(base, source_close_usd="-1"),
               dict(base, admissible_close_usd="101"), dict(base, cash_failure="true"),
               dict(base, share_factor_from_anchor="2"), dict(base, source_rows="2"),
               dict(base, unit="EUR"), dict(base, admissible="CANDIDATE")]
        incomplete = dict(base)
        del incomplete["reason"]
        bad.append(incomplete)
        for item in bad:
            with self.subTest(item=item):
                self.assertEqual(get_quote(item)["status"], "STOP")
        self.assertEqual(engine.PriceBook([base, base]).quote(*tuple(base[k] for k in engine.KEY))["status"], "STOP")
        missing_key = dict(base)
        del missing_key["security_id"]
        self.assertEqual(engine.PriceBook([missing_key]).quote(*tuple(base[k] for k in engine.KEY))["status"], "STOP")

    def test_pfe_basis_discontinuity_and_absent_source_remain_unknown(self):
        basis = row(security_id="CUSIP.PFE", source_status="unresolved_price_basis",
                    source_close_usd="", basis_failure="true", admissible="UNKNOWN",
                    admissible_close_usd="", reason="UNSUPPORTED_QUOTE_STATUS;INVALID_PRICE;BASIS_FAILURE")
        quote = get_quote(basis)
        self.assertEqual(quote["status"], "UNKNOWN")
        self.assertIsNone(quote["value_usd"])
        absent = row(security_id="CUSIP.PFE", source_rows="0", source_status="", source_close_usd="",
                     share_factor_from_anchor="", cash_failure="", basis_failure="", admissible="UNKNOWN",
                     admissible_close_usd="", reason="SOURCE_MISSING")
        self.assertEqual(get_quote(absent)["status"], "UNKNOWN")
        self.assertEqual(engine.gate(quote, 4, 0, True)["valuation"], "UNKNOWN")


class GateTests(unittest.TestCase):
    def test_gate_distinguishes_zero_unknown_pending_and_rights(self):
        quote = dict(status="UNKNOWN")
        self.assertEqual(engine.gate(quote, 0, 0, False),
                         dict(submission="NOT_REQUIRED", execution="NOT_REQUIRED",
                              valuation="NOT_REQUIRED", old_rights="NO_OLD_RIGHTS"))
        self.assertEqual(engine.gate(quote, 0, 1, True),
                         dict(submission="SIGNAL_MARK_REQUIRED", execution="UNKNOWN",
                              valuation="UNKNOWN", old_rights="SEPARATE_RIGHTS_CHECK"))
        self.assertEqual(engine.gate(quote, None, 0, None)["valuation"], "UNKNOWN")
        self.assertEqual(engine.gate(quote, 1, None, None)["execution"], "UNKNOWN")
        self.assertEqual(engine.gate(quote, 1, 0, True)["old_rights"], "SEPARATE_RIGHTS_CHECK")
        self.assertEqual(engine.gate(get_quote(), 0, 1, False)["valuation"], "DEPEND_ON_FILL")
        with self.assertRaises(engine.Stop):
            engine.gate(quote, 0, 0, 0)


class ExecutionTests(unittest.TestCase):
    def run_order(self, o=None, h=None, m=None, q=None, *, inventory=True,
                  mark_verified=False, day="2020-02-03"):
        return engine.execute_order(o or order(), h or holding(), m or mark(), day,
                                    get_quote() if q is None else q, inventory_complete=inventory,
                                    mark_verified=mark_verified)

    def test_touch_buy_and_sell_limit_inclusive_exact_commission(self):
        buy = self.run_order(q=get_quote(source_close_usd="105.01", admissible_close_usd="105.01"))
        self.assertEqual(buy["status"], "FULL")
        self.assertEqual(buy["archived_fill"], 5)
        self.assertEqual(buy["commission_usd"], Fraction(5) * Fraction(10501, 100) * Fraction(3, 10000))
        sell = order(signed_order="-5", order_limit_usd="95.01")
        sold = self.run_order(o=sell, q=get_quote(source_close_usd="95.01", admissible_close_usd="95.01"))
        self.assertEqual(sold["status"], "FULL")
        self.assertEqual(sold["archived_fill"], -5)

    def test_outside_limit_rejects_but_unknown_is_not_reject(self):
        quote = get_quote(source_close_usd="105.0101", admissible_close_usd="105.0101")
        result = self.run_order(q=quote)
        self.assertEqual((result["status"], result["archived_fill"], result["fill_price_usd"], result["commission_usd"]),
                         ("REJECT", 0, "", 0))
        q = dict(get_quote(), status="UNKNOWN", value_usd=None, candidate_usd=Fraction(1))
        result = self.run_order(q=q)
        self.assertEqual((result["status"], result["archived_fill"]), ("UNKNOWN", ""))

    def test_invalid_order_holdings_mark_and_time_stop(self):
        cases = [dict(o=order(signed_order="1.5")),
                 dict(o=order(signed_order="0")),
                 dict(o=order(order_limit_usd="105.02")),
                 dict(o=order(signed_order="-11", order_limit_usd="95.01")),
                 dict(h=holding(held_shares="11")),
                 dict(h=holding(model="B")),
                 dict(m=mark(active="0")),
                 dict(m=mark(mark_usd="100.02")),
                 dict(m=mark(signal_at_utc="2020-01-31T23:00:00")),
                 dict(m=mark(signal_at_utc="2020-01-31T22:00:00+00:00")),
                 dict(m=mark(next_session="2020-02-04")),
                 dict(day="2020-02-04"),
                 dict(q=dict(get_quote(), date="2020-02-04")),
                 dict(q=dict(get_quote(), status="STOP")),
                 dict(q=dict(get_quote(), status="UNKNOWN"))]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(engine.Stop):
                self.run_order(**case)

    def test_unsupported_model_stops_even_when_holding_key_matches(self):
        with self.assertRaises(engine.Stop):
            self.run_order(o=order(model="X"), h=holding(model="X"))

    def test_r21_six_fields_require_explicit_mark_attestation(self):
        fields = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
        r21 = {field: mark()[field] for field in fields}
        self.assertEqual(self.run_order(m=r21)["status"], "UNKNOWN")
        self.assertEqual(self.run_order(m=r21, mark_verified=True)["status"], "FULL")
        self.assertEqual(self.run_order(m=mark(), mark_verified=False)["status"], "FULL")
        for extra in ({"admission": "CONDITIONAL"},
                      {"admission": "CONDITIONAL", "nominal_mark_admitted": "1"},
                      {"admission": "CONDITIONAL", "nominal_mark_admitted": "0",
                       "mark_status": "conditional_nominal_close"},
                      {"admission": "UNKNOWN", "nominal_mark_admitted": "1",
                       "mark_status": "conditional_nominal_close"}):
            with self.subTest(extra=extra):
                self.assertEqual(self.run_order(m=dict(r21, **extra), mark_verified=True)["status"], "UNKNOWN")
        for replacement in ({"signal": "2020-01-30"}, {"security_id": "CUSIP.OTHER"},
                            {"signal_at_utc": "2020-01-31T22:00:00+00:00"},
                            {"mark_usd": "100.02"}, {"next_session": "2020-02-04"}):
            with self.subTest(replacement=replacement), self.assertRaises(engine.Stop):
                self.run_order(m=dict(r21, **replacement), mark_verified=True)

    def test_oversell_from_declared_holding_stops_without_holding(self):
        o = order(held_at_signal="2", signed_order="-3", order_limit_usd="95.01")
        with self.assertRaises(engine.Stop):
            engine.execute_order(o, None, None, "", None, inventory_complete=False)

    def test_known_conflicts_stop_even_if_other_fields_are_missing(self):
        zero_o = order(held_at_signal="0")
        zero_h = holding(held_shares="0")
        with self.assertRaises(engine.Stop):
            self.run_order(o=zero_o, h=zero_h, m=mark(active="0"), inventory=False)
        with self.assertRaises(engine.Stop):
            engine.execute_order(order(), None, mark(signal_at_utc="2020-01-31T22:00:00+00:00"),
                                 "2020-02-03", get_quote(), inventory_complete=False)
        with self.assertRaises(engine.Stop):
            engine.execute_order(order(), holding(), None, "2020-02-04", get_quote(),
                                 inventory_complete=True)

    def test_zero_limit_from_cent_floor_is_valid_and_rejects_positive_close(self):
        o = order(signal_mark_usd="0.001", order_limit_usd="0")
        h = holding(mark_usd="0.001")
        m = mark(mark_usd="0.001")
        result = self.run_order(o=o, h=h, m=m)
        self.assertEqual(result["status"], "REJECT")

    def test_sell_inactive_allowed_zero_requires_complete_inventory(self):
        sell = order(signed_order="-5", order_limit_usd="95.01")
        self.assertEqual(self.run_order(o=sell, m=mark(active="0"))["status"], "FULL")
        zero_o = order(held_at_signal="0")
        zero_h = holding(held_shares="0")
        self.assertEqual(self.run_order(o=zero_o, h=zero_h, inventory=False)["status"], "UNKNOWN")
        self.assertEqual(self.run_order(o=zero_o, h=zero_h, inventory=True)["status"], "FULL")

    def test_missing_holding_calendar_or_mark_is_unknown(self):
        self.assertEqual(engine.execute_order(order(), None, mark(), "2020-02-03", get_quote(),
                                              inventory_complete=True)["status"], "UNKNOWN")
        self.assertEqual(self.run_order(m=mark(admission="UNKNOWN"))["status"], "UNKNOWN")
        self.assertEqual(self.run_order(day="")["status"], "UNKNOWN")

    def test_observed_partial_or_wrong_sign_stop(self):
        for value in ("1", "-5", "6", "0.5"):
            with self.subTest(value=value), self.assertRaises(engine.Stop):
                engine.validate_observed(order(), {"archived_fill": value})
        for value in ("", "0", "5"):
            self.assertTrue(engine.validate_observed(order(), {"archived_fill": value}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
