"""Изолированные проверки условной переоценки на искусственных входах"""

import copy
import csv
import hashlib
import io
import json
import sys
import unittest
from fractions import Fraction
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import quote


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def table(fields, rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def seal(module, packages, orders):
    result = []
    for package in sorted(packages):
        entries = sorted(tuple(row[name] for name in module.ORDER_FIELDS) for row in orders
                         if tuple(row[name] for name in module.ORDER_FIELDS[:3]) == package)
        payload = json.dumps([package, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        result.append(dict(zip(module.PACKET_FIELDS[:3], package), order_count=str(len(entries)),
                           orders_sha256=sha(payload)))
    return table(module.PACKET_FIELDS, result)


T = ("2020-09-30", "2020-10-08", "CUSIP.00206R102")
MRK_JUNE = ("2020-05-29", "2020-06-12", "CUSIP.58933Y105")
MRK_DEC = ("2020-11-30", "2020-12-14", "CUSIP.58933Y105")
PFE = ("2020-10-30", "2020-11-17", "CUSIP.717081103")


def fixture(key=T, *, model="H", close="31.75", amount="0.13", neighbor=False,
            broken_basis=False, base_ok=False, base_stop=False, with_order=False):
    module = quote.bridge(ROOT)
    cond = quote.conditional(ROOT)
    signal, day, security_id = key
    name = "T" if security_id == T[2] else "PFE" if security_id == PFE[2] else "MRK"
    order = dict(model=model, signal=signal, execution=day, security_id=security_id,
                 held_at_signal="1", signed_order="-1", signal_mark_usd="32", order_limit_usd="30.40")
    package = (model, signal, day)
    orders = [order] if with_order else []
    raw_orders = table(module.ORDER_FIELDS, orders)
    raw_manifest = seal(module, [package], orders)
    packet = module.prepare(ROOT, raw_orders, sha(raw_orders), raw_manifest, sha(raw_manifest))
    next_day = {T: "2020-10-09", MRK_JUNE: "2020-06-15", MRK_DEC: "2020-12-15", PFE: "2020-11-18"}[key]
    raw_sessions = table(("signal", "date"), [dict(signal=signal, date=day), dict(signal=signal, date=next_day)])
    price = dict(signal=signal, date=day, security_id=security_id, source_rows="1",
                 source_status="conditional_nominal_vendor_close", source_close_usd=close,
                 share_factor_from_anchor="1.0", cash_failure="true", basis_failure="false",
                 unit="USD", admissible="UNKNOWN", admissible_close_usd="", reason="CASH_FAILURE")
    if broken_basis:
        price.update(basis_failure="true", reason="CASH_FAILURE;BASIS_FAILURE")
    if base_ok:
        price.update(cash_failure="false", admissible="OK", admissible_close_usd=close, reason="")
    if base_stop:
        price.update(source_status="synthetic_inconsistent_source", admissible_close_usd=close)
    price_rows = [price]
    if neighbor:
        price_rows.append(dict(price, date=next_day, source_close_usd="21.25"))
    raw_prices = table(module.PRICE_REQUIRED, price_rows)
    planned = "2021-01-08" if key == MRK_DEC else "2020-11-02" if key == T else "2020-07-07"
    condition = dict(signal=signal, date=day, security_id=security_id, symbol=name, price="UNKNOWN",
                     event="STOP", cause="CASH_FAILURE", date_status="UNKNOWN_CONFLICT" if key == T else "SYNTHETIC",
                     candidate_usd=amount, planned=planned, alternative=next_day if key == T else "", source_action="STOP")
    raw_conditions = table(cond.CONDITION_FIELDS, [condition])
    window = quote.open_window(ROOT, packet, signal, raw_sessions, sha(raw_sessions), raw_prices, sha(raw_prices),
                               raw_conditions, sha(raw_conditions))
    proof = dict(signal=signal, date=day, security_id=security_id, price_file_sha256=sha(raw_prices),
                 conditions_file_sha256=sha(raw_conditions), price_row_sha256=cond.row_digest(price),
                 conditions_row_sha256=cond.row_digest(condition), source_close_usd=close, event_date=day,
                 event_amount_usd=amount, event_unit="USD/share", planned_date=planned,
                 status="CONFIRMED", evidence_id="synthetic-test-proof")
    evidence = dict(model=model, signal=signal, date=day, security_id=security_id,
                    scope="VALUATION_ONLY", origin="SYNTHETIC", proof=proof)
    holding = dict(model=model, signal=signal, security_id=security_id, held_shares="1", mark_usd="32")
    mark = dict(signal=signal, security_id=security_id, active="1", signal_at_utc=signal + "T23:00:00+00:00",
                next_session=day, mark_usd="32")
    return dict(window=window, packet=packet, evidence=evidence, model=model, order=order if with_order else None, holding=holding, mark=mark,
                price=price, condition=condition, raw_prices=raw_prices, raw_conditions=raw_conditions,
                raw_sessions=raw_sessions, key=key)


def evaluate(f, *, evidence=None, trusted=None, **options):
    signal, day, security_id = f["key"]
    proof = f["evidence"] if evidence is None else evidence
    trusted = (quote.scope_digest(ROOT, proof),) if trusted is None else trusted
    settings = dict(held_after=1, pending_order=0, position_verified=True,
                    allow_conditional=True, evidence=proof, trusted_evidence_sha256=trusted)
    settings.update(options)
    return f["window"].valuation(f["model"], day, security_id, **settings)


def synthetic_cases():
    """Показать условные и отвергнутые варианты без реальных разрешений"""
    cases = []

    def add(name, f, outcome, expected, value="", base_status="UNKNOWN"):
        actual = "" if outcome["value_usd"] is None else str(outcome["value_usd"])
        if outcome["base_status"] != base_status or outcome["status"] != expected or actual != value:
            raise AssertionError((name, outcome, expected, value))
        cases.append(dict(case=name, origin="SYNTHETIC", real_approval="NONE",
                          model=outcome["model"], signal=outcome["signal"], date=outcome["date"],
                          security_id=outcome["security_id"], base_status=outcome["base_status"],
                          base_reason=outcome["base_reason"], base_source_status=outcome["base_source_status"],
                          valuation_status=outcome["status"], value_usd=actual, source=outcome["source"],
                          reason=outcome["reason"], check="PASS"))

    june = fixture(MRK_JUNE, close="17.43", amount="0.21")
    dec = fixture(MRK_DEC, close="19.67", amount="0.22")
    t = fixture(T, close="31.75", amount="0.13")
    assert all(f["packet"].orders == [] for f in (june, dec, t))
    add("mrk_june_valuation", june, evaluate(june), "CONDITIONAL_ONLY", str(Fraction("17.43")))
    add("mrk_dec_valuation", dec, evaluate(dec), "CONDITIONAL_ONLY", str(Fraction("19.67")))
    add("t_valuation", t, evaluate(t), "CONDITIONAL_ONLY", str(Fraction("31.75")))
    add("zero_no_order", t, evaluate(t, held_after=0), "NOT_REQUIRED")
    stopped = fixture(T, base_stop=True)
    add("zero_source_stop", stopped, evaluate(stopped, held_after=0), "NOT_REQUIRED", base_status="STOP")
    add("unknown_position", t, evaluate(t, held_after=None), "UNKNOWN")
    add("open_order", t, evaluate(t, held_after=0, pending_order=1), "UNKNOWN")
    add("missing_scope_digest", t, evaluate(t, trusted=()), "UNKNOWN")
    add("opt_in_missing", t, evaluate(t, allow_conditional=False), "UNKNOWN")
    for name, changes in [
        ("t_date_substitution", {"event_date": "2020-10-09"}),
        ("cash_amount_substitution", {"event_amount_usd": "0.14"}),
        ("unit_substitution", {"event_unit": "USD/lot"}),
        ("source_substitution", {"price_file_sha256": "0" * 64}),
    ]:
        altered = copy.deepcopy(t["evidence"])
        altered["proof"].update(changes)
        add(name, t, evaluate(t, evidence=altered), "UNKNOWN")
    other = fixture(T, close="31.75", amount="0.13", neighbor=True)
    add("neighbor_price_file", t, evaluate(t, evidence=other["evidence"]), "UNKNOWN")
    neighbor = dict(other["price"], date="2020-10-09", source_close_usd="21.25")
    altered = copy.deepcopy(other["evidence"])
    altered["proof"]["price_row_sha256"] = quote.conditional(ROOT).row_digest(neighbor)
    altered["proof"]["source_close_usd"] = "21.25"
    add("neighbor_price_row", other, evaluate(other, evidence=altered), "UNKNOWN")
    altered = copy.deepcopy(t["evidence"])
    altered["scope"] = "FILL"
    add("scope_substitution", t, evaluate(t, evidence=altered), "UNKNOWN")
    pfe = fixture(PFE, close="20.25", amount="0.10", broken_basis=True)
    add("pfe_basis_break", pfe, evaluate(pfe), "UNKNOWN")
    return cases


class QuoteTests(unittest.TestCase):
    def test_synthetic_fixture_defaults_to_empty_committed_packet(self):
        for key in (T, MRK_JUNE, MRK_DEC, PFE):
            with self.subTest(key=key):
                f = fixture(key)
                self.assertEqual(f["packet"].orders, [])
                self.assertIsNone(f["order"])

    def test_synthetic_cases_are_all_checked(self):
        cases = synthetic_cases()
        self.assertEqual(len(cases), 17)
        self.assertTrue(all(row["origin"] == "SYNTHETIC" and row["real_approval"] == "NONE" and row["check"] == "PASS" for row in cases))
        by_name = {row["case"]: row for row in cases}
        self.assertEqual((by_name["zero_no_order"]["base_reason"], by_name["zero_no_order"]["base_source_status"]),
                         ("CASH_FAILURE", "conditional_nominal_vendor_close"))
        self.assertEqual((by_name["zero_source_stop"]["base_status"], by_name["zero_source_stop"]["base_reason"],
                          by_name["zero_source_stop"]["base_source_status"]),
                         ("STOP", "CONTRADICTORY_UNKNOWN_ROW", "synthetic_inconsistent_source"))

    def test_base_unknown_and_zero_are_distinct(self):
        f = fixture()
        zero = evaluate(f, held_after=0)
        self.assertEqual((zero["base_status"], zero["base_price_usd"], zero["status"], zero["value_usd"]),
                         ("UNKNOWN", None, "NOT_REQUIRED", None))
        self.assertEqual((zero["base_reason"], zero["base_source_status"]),
                         ("CASH_FAILURE", "conditional_nominal_vendor_close"))
        open_order = evaluate(f, held_after=0, pending_order=1)
        self.assertEqual((open_order["base_status"], open_order["status"], open_order["value_usd"]),
                         ("UNKNOWN", "UNKNOWN", None))
        self.assertEqual(evaluate(f, held_after=0, position_verified=False)["status"], "UNKNOWN")
        self.assertEqual(evaluate(f, held_after=0, pending_order=None)["status"], "UNKNOWN")

    def test_base_stop_retained_when_valuation_not_required(self):
        stopped = evaluate(fixture(base_stop=True), held_after=0)
        self.assertEqual((stopped["base_status"], stopped["base_reason"], stopped["base_source_status"]),
                         ("STOP", "CONTRADICTORY_UNKNOWN_ROW", "synthetic_inconsistent_source"))
        self.assertEqual((stopped["status"], stopped["value_usd"]), ("NOT_REQUIRED", None))

    def test_invalid_key_stops_before_not_required_gate(self):
        f = fixture()
        _, day, security_id = f["key"]
        for invalid in ("", " " + security_id, security_id + " ", None, 17):
            with self.subTest(security_id=invalid), self.assertRaises(quote.Stop) as caught:
                f["window"].valuation("H", day, invalid, held_after=0, pending_order=0,
                                      position_verified=True)
            self.assertEqual(caught.exception.key["security_id"], invalid)
            self.assertEqual((caught.exception.action, caught.exception.reason), ("valuation", "invalid security key"))
        for invalid in ([], "", " H", 17):
            with self.subTest(model=invalid), self.assertRaises(quote.Stop) as caught:
                f["window"].valuation(invalid, day, security_id, held_after=0, pending_order=0,
                                      position_verified=True)
            self.assertEqual(caught.exception.key["model"], invalid)
            self.assertEqual((caught.exception.action, caught.exception.reason), ("valuation", "invalid model key"))

    def test_scope_and_book_cannot_be_substituted(self):
        f = fixture()
        for field, value in (("model", "B"), ("signal", "2020-08-31"), ("date", "2020-10-09"),
                             ("security_id", "CUSIP.OTHER"), ("scope", "FILL"), ("origin", "REAL")):
            altered = copy.deepcopy(f["evidence"])
            altered[field] = value
            with self.subTest(field=field):
                self.assertEqual(evaluate(f, evidence=altered)["status"], "UNKNOWN")
        with self.assertRaises(quote.Stop):
            f["window"].valuation("B", f["key"][1], f["key"][2], held_after=1, pending_order=0,
                                  position_verified=True)
        other_book = fixture(model="B")
        transferred = other_book["window"].valuation("B", f["key"][1], f["key"][2], held_after=1,
                         pending_order=0, position_verified=True, allow_conditional=True,
                         evidence=f["evidence"], trusted_evidence_sha256=(quote.scope_digest(ROOT, f["evidence"]),))
        self.assertEqual((transferred["status"], transferred["value_usd"]), ("UNKNOWN", None))

    def test_nonvaluation_action_preserved_and_proof_not_used(self):
        f = fixture()
        for action in ("FILL", "SIGNAL_MARK", "LIMIT"):
            with self.subTest(action=action):
                result = evaluate(f, action=action)
                self.assertEqual((result["action"], result["status"], result["value_usd"]), (action, "NOT_PERMITTED", None))
                self.assertEqual(result["base_status"], "UNKNOWN")

    def test_conditional_does_not_change_base_fills_mark_or_limit(self):
        """Остаток задан отдельно и не выводится из UNKNOWN исхода продажи"""
        f = fixture(with_order=True)
        window, (_, day, security_id) = f["window"], f["key"]
        original = window.quote(day, security_id)
        # Условная позиция - отдельное предположение для этого изолированного теста
        approved = evaluate(f)
        self.assertEqual(approved["status"], "CONDITIONAL_ONLY")
        self.assertEqual(window.quote(day, security_id), original)
        outcome = window.fills([f["holding"]], [f["mark"]], inventory_complete=True, mark_verified=True)
        self.assertEqual((outcome[0]["status"], outcome[0]["archived_fill"]), ("UNKNOWN", ""))
        self.assertEqual(f["packet"].orders[0]["order_limit_usd"], "30.40")
        engine = f["packet"]._engine
        with self.assertRaises(ValueError):
            engine.execute_order(f["order"], f["holding"], f["mark"], day, approved,
                                 inventory_complete=True, mark_verified=True)
        mark_as_approval = engine.execute_order(f["order"], f["holding"], approved, day, original,
                                                inventory_complete=True, mark_verified=True)
        self.assertNotEqual(mark_as_approval["status"], "FULL")
        with self.assertRaises(TypeError):
            window.fills([f["holding"]], [f["mark"]], conditional_quote=approved)

    def test_real_sources_remain_unknown_without_creating_approval(self):
        module = quote.bridge(ROOT)
        signal, day, security_id = T
        package = ("H", signal, "2020-10-01")
        orders = table(module.ORDER_FIELDS, [])
        manifest = seal(module, [package], [])
        packet = module.prepare(ROOT, orders, sha(orders), manifest, sha(manifest))
        sessions = (ROOT / "research/hq_reviews/r25/inputs/sessions.csv").read_bytes()
        prices = (ROOT / "research/hq_reviews/r25/results/terra_a/closes.csv").read_bytes()
        conditions = (ROOT / "research/hq_reviews/r27/inputs/conditions.csv").read_bytes()
        window = quote.open_window(ROOT, packet, signal, sessions,
                                   "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b", prices,
                                   quote.HISTORICAL_PRICE_SHA, conditions, quote.HISTORICAL_CONDITIONS_SHA)
        result = window.valuation("H", day, security_id, held_after=1, pending_order=0,
                                  position_verified=True, allow_conditional=True)
        self.assertEqual((result["base_status"], result["status"], result["value_usd"]), ("UNKNOWN", "UNKNOWN", None))
        self.assertEqual(result["reason"], "HISTORICAL_AUTHORIZATION_ABSENT")
        self.assertEqual((result["base_reason"], result["base_source_status"]),
                         ("CASH_FAILURE", "conditional_nominal_vendor_close"))
        synthetic = fixture(T)
        result = window.valuation("H", day, security_id, held_after=1, pending_order=0,
                                  position_verified=True, allow_conditional=True,
                                  evidence=synthetic["evidence"],
                                  trusted_evidence_sha256=(quote.scope_digest(ROOT, synthetic["evidence"]),))
        self.assertEqual((result["status"], result["value_usd"]), ("UNKNOWN", None))

    def test_wrong_trust_key_date_or_mutated_window_is_stopped(self):
        f = fixture()
        evidence = copy.deepcopy(f["evidence"])
        self.assertEqual(evaluate(f, trusted=())["status"], "UNKNOWN")
        with self.assertRaises(quote.Stop):
            f["window"].valuation("H", "2020-10-10", f["key"][2], held_after=1,
                                  pending_order=0, position_verified=True)
        with self.assertRaises(quote.Stop):
            f["window"]._price_bytes = b"other"
        with self.assertRaises(quote.Stop):
            del f["window"]._conditions_sha
        with self.assertRaises(quote.Stop):
            evaluate(f, held_after=-1)
        with self.assertRaises(quote.Stop):
            evaluate(f, held_after="1.5")
        self.assertEqual(evaluate(f, evidence={}, trusted=())["status"], "UNKNOWN")
        self.assertEqual(evidence["origin"], "SYNTHETIC")

    def test_ordinary_price_uses_base_without_conditional_approval(self):
        f = fixture(base_ok=True)
        result = f["window"].valuation("H", f["key"][1], f["key"][2], held_after=1,
                                       pending_order=0, position_verified=True)
        self.assertEqual((result["base_status"], result["status"], result["value_usd"]),
                         ("OK", "OK", Fraction("31.75")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
