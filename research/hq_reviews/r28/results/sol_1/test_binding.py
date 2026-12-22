"""Подмены описи, состава и состояния при передаче решения"""

from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from binding import Refusal, Sources, bind_decision, csv_rows, digest, serialize
from run import archived_input, next_decision, read_control, synthetic_input
from submission import canonical_mark, nominal_orders


ROOT = Path.cwd()
SIGNAL = "2020-02-28"
KEY = "M", SIGNAL
FE = "CUSIP.337932107"


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.sources = Sources(ROOT)
        self.intake, self.catalog = self.sources.catalog()
        self.archived, self.holdings, _, self.fixtures = read_control(self.sources)

    def fixture(self, key=KEY):
        return synthetic_input(self.sources, self.intake, self.catalog, self.fixtures[key])

    def supplier_inventory(self, decision):
        key = decision.state["model"],decision.state["signal"]
        forecast = self.catalog.forecast(*key)
        files = {**forecast.files, **serialize(self.intake, decision)}
        raw = self.intake.encode(dict(model=key[0], signal=key[1], complete=True,
                                      hashes={name:digest(content) for name,content in files.items()}))
        return raw, digest(raw)

    def test_external_fixture_uses_shared_class_and_prepares_m(self):
        decision, raw, expected = self.fixture()
        packet = bind_decision(ROOT, decision, raw, expected)
        adapter = self.sources.adapter()
        self.assertIs(type(packet), adapter.PinnedPacket)
        self.assertEqual((packet.inventory, packet.inventory_sha256), (raw, expected))
        with TemporaryDirectory() as directory:
            job = adapter.prepare(ROOT, packet, Path(directory) / "job")
            self.assertEqual((job.positions, len(job.cases)), (17, 4))
            self.assertFalse(job.output.exists())

    def test_different_nonempty_account_uses_same_binding(self):
        forecast = self.catalog.forecast("B", SIGNAL)
        sid = json.loads(forecast.lock)["ids"][0]
        source = self.catalog.csv(Path("research/hq_reviews/r25/results/sol_1/output/marks.csv"))
        price = next(Fraction(r["mark_usd"]) for r in source if (r["signal"],r["security_id"]) == (SIGNAL,sid))
        state = dict(model="B", signal=SIGNAL, nav_usd=str(3210 + 2*price + Fraction("3.25")),
                     settled_usd="3210", unsettled_usd="2", rights_usd="1.25")
        holdings = (dict(model="B", signal=SIGNAL, security_id=sid, held_shares="2"),)
        decision = next_decision(self.sources, self.catalog, state, holdings)
        raw, expected = self.supplier_inventory(decision)
        packet = bind_decision(ROOT, decision, raw, expected)
        result = csv_rows(packet.packet.files["holdings.csv"])
        self.assertEqual((result[0]["security_id"], result[0]["held_shares"], len(result)), (sid, "2", 16))
        self.assertEqual(packet.inventory_sha256, expected)

    def test_missing_exit_and_duplicate_position_keep_full_key(self):
        decision, raw, expected = self.fixture()
        row = next(r for r in decision.holdings if r["security_id"] == FE)
        for records in (tuple(r for r in decision.holdings if r != row), (*decision.holdings, row)):
            with self.subTest(count=len(records)), self.assertRaises(Refusal) as raised:
                bind_decision(ROOT, replace(decision, holdings=records), raw, expected)
            self.assertEqual((raised.exception.status, raised.exception.key), ("STOP", (*KEY, FE)))

    def test_resealed_alternative_cannot_replace_external_pin(self):
        decision, raw, expected = self.fixture()
        adjusted = {**decision.state, "settled_usd":"100001", "nav_usd":str(Fraction(decision.state["nav_usd"])+1)}
        other = replace(decision, state=adjusted)
        changed, _ = self.supplier_inventory(other)
        with self.assertRaisesRegex(Refusal, "SHA-256 независимой описи изменен"):
            bind_decision(ROOT, other, changed, expected)
        with self.assertRaisesRegex(Refusal, "файлы отличаются"):
            bind_decision(ROOT, other, raw, expected)

    def test_book_and_forecast_are_fixed(self):
        decision, raw, expected = self.fixture()
        with self.assertRaisesRegex(Refusal, "опись другой книги"):
            bind_decision(ROOT, replace(decision, state={**decision.state, "model": "H"}), raw, expected)
        receipt = json.loads(raw)
        receipt["hashes"]["forecast.json"] = "0"*64
        pin = self.intake.encode(receipt)
        with self.assertRaisesRegex(Refusal, "хеш прогноза"):
            bind_decision(ROOT, decision, pin, digest(pin))

    def test_legacy_serialization_follows_numeric_comparison(self):
        key = "M", "2020-01-31"
        decision, legacy, legacy_sha = archived_input(self.sources, self.intake, self.catalog,
                                                    self.archived, self.holdings, key)
        raw, expected = self.supplier_inventory(decision)
        self.assertNotEqual(raw, legacy)
        bound = bind_decision(ROOT, decision, raw, expected)
        self.assertEqual((bound.inventory, bound.inventory_sha256), (legacy, legacy_sha))
        self.assertNotIn("next_session", csv_rows(bound.packet.files["marks.csv"])[0])
        changed = replace(decision, state={
            **decision.state,
            "nav_usd":str(Fraction(decision.state["nav_usd"]) + 1),
            "settled_usd":str(Fraction(decision.state["settled_usd"]) + 1),
        })
        alternate, alternate_sha = self.supplier_inventory(changed)
        with self.assertRaisesRegex(Refusal, "отличается от ожидаемого"):
            bind_decision(ROOT, changed, alternate, alternate_sha)

    def test_incomplete_inventory_stays_unknown(self):
        decision, raw, _ = self.fixture()
        receipt = json.loads(raw)
        receipt["complete"] = False
        raw = self.intake.encode(receipt)
        with self.assertRaises(Refusal) as raised:
            bind_decision(ROOT, decision, raw, digest(raw))
        self.assertEqual(raised.exception.status, "UNKNOWN")

    def test_decimal_legacy_marks_preserve_value(self):
        for previous, result in (("94.0","94"), ("54.7200","54.72"), ("0.001000","0.001")):
            with self.subTest(previous=previous):
                self.assertEqual(canonical_mark(previous), result)
                self.assertEqual(Fraction(previous), Fraction(result))

    def test_orders_use_signal_before_book_and_keep_limit_cents(self):
        source = [
            dict(model="B", signal="2020-01-31", execution="2020-02-03", security_id="1"),
            dict(model="H", signal="2019-12-31", execution="2020-01-02", security_id="2"),
            dict(model="B", signal="2019-12-31", execution="2020-01-02", security_id="3"),
        ]
        result = nominal_orders(dict(row, signal_mark_usd="94.0", order_limit_usd="99.00") for row in source)
        self.assertEqual([row["security_id"] for row in result], ["3", "2", "1"])
        self.assertTrue(all(row["signal_mark_usd"] == "94" and row["order_limit_usd"] == "99.00" for row in result))


if __name__ == "__main__":
    unittest.main()
