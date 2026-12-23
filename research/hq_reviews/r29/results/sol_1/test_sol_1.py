"""Авторские проверки публичных входов, отказов и границы доступа"""

from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r29.results.sol_1"

from .binding import bind_decision
from .cases import isolated
from .controls import SavedAccounts
from .sources import DECISION, SLOTS, TARGETS, Refusal, Sources, digest, table
from .submission import CHECKS, R20, R22, submit


ROOT = HERE.parents[4]


class PublicInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = Sources(ROOT)
        cls.accounts = SavedAccounts(cls.sources)
        cls.key = ("H", "2020-01-31")
        cls.account, cls.inventory = cls.accounts.prepare(cls.key)

    def test_bad_inventory_hash_has_no_dependency_reads(self):
        with patch.object(Sources, "prior", side_effect=AssertionError("доступ до хеша")):
            with self.assertRaisesRegex(Refusal, "SHA-256 отличается"):
                bind_decision(ROOT, self.account, self.inventory, "0"*64, mode="OWN")

    def test_invalid_mode_and_no_archive_on_later_date(self):
        slot, later, _ = isolated(self.sources)
        with self.assertRaisesRegex(Refusal, "укажи режим"):
            bind_decision(ROOT, self.account, self.inventory, digest(self.inventory), mode=slot["path"])
        with self.assertRaisesRegex(Refusal, "нет архивной описи") as stopped:
            bind_decision(ROOT, later, self.inventory, digest(self.inventory), mode="REPLAY")
        self.assertEqual(stopped.exception.status, "UNKNOWN")

    def test_incomplete_and_noncanonical_inventory(self):
        bad = json.loads(self.inventory)
        bad["complete"] = False
        raw = self.accounts.intake.encode(bad)
        with self.assertRaisesRegex(Refusal, "полнота описи") as stopped:
            bind_decision(ROOT, self.account, raw, digest(raw), mode="OWN")
        self.assertEqual(stopped.exception.status, "UNKNOWN")
        raw = self.inventory + b"\n"
        with self.assertRaisesRegex(Refusal, "канонического формата"):
            bind_decision(ROOT, self.account, raw, digest(raw), mode="OWN")

    def test_declared_own_nav_and_marks_still_checked(self):
        data = self.accounts.intake
        for decision, message in (
            (replace(self.account, state=dict(self.account.state, nav_usd="1")), "NAV"),
            (replace(self.account, marks=(dict(self.account.marks[0], mark_usd="1"), *self.account.marks[1:])),
             "mark_usd отличается"),
            (replace(self.account, marks=self.account.marks[1:]), "состав ключей"),
        ):
            with self.subTest(message=message):
                # Согласованный хеш искусственной описи не делает ее правильной по существу
                inv = json.loads(self.inventory)
                files = self.accounts.prior.serialize(data, decision)
                inv["hashes"].update({name: digest(raw) for name, raw in files.items()})
                raw = data.encode(inv)
                with self.assertRaisesRegex(Refusal, message):
                    bind_decision(ROOT, decision, raw, digest(raw), mode="OWN")

    def test_later_own_packet_keeps_manifest_and_matrices(self):
        key = ("M", "2020-02-28")
        api = self.accounts.api
        data = self.accounts.intake
        catalog = self.accounts.catalog
        state = dict(model=key[0], signal=key[1], nav_usd="12.34", settled_usd="12.34", unsettled_usd="0", rights_usd="0")
        decision = api.prepare(state, (), inventory_complete=True, inventory_as_of_utc=key[1]+"T23:00:00+00:00",
                               **self.accounts.prior.window_inputs(catalog, key[1]))
        forecast = catalog.forecast(*key)
        files = {**forecast.files, **self.accounts.prior.serialize(data, decision)}
        pins = {name: digest(raw) for name, raw in files.items()}
        inventory = data.encode(dict(model=key[0], signal=key[1], complete=True, hashes=pins))
        result = bind_decision(ROOT, decision, inventory, digest(inventory), mode="OWN")
        self.assertIsInstance(result, self.accounts.inherited.adapter().PinnedPacket)
        self.assertEqual((result.inventory, result.inventory_sha256), (inventory, digest(inventory)))
        self.assertEqual(result.packet.files, files)
        self.assertEqual(result.packet.matrices, forecast.matrices)
        self.assertEqual(result.packet.lock, catalog.bind(forecast, {n: files[n] for n in files if n != "forecast.json"},
                                                         json.loads(inventory)).lock)

    def test_bind_own_rejects_replaced_forecast(self):
        inv = json.loads(self.inventory)
        inv["hashes"]["forecast.json"] = "0"*64
        raw = self.accounts.intake.encode(inv)
        with self.assertRaisesRegex(Refusal, "другого прогноза"):
            bind_decision(ROOT, self.account, raw, digest(raw), mode="OWN")

    def test_bad_target_hash_precedes_schedule_read(self):
        slot, decision, targets = isolated(self.sources)
        payload = table(targets, TARGETS)
        with patch.object(Sources, "slots", side_effect=AssertionError("доступ до хеша")):
            with self.assertRaisesRegex(Refusal, "SHA-256 отличается"):
                submit(ROOT, slot, decision, payload, "0"*64)
            with self.assertRaises(Refusal) as stopped:
                submit(ROOT, slot, decision, payload, None)
        self.assertEqual(stopped.exception.status, "UNKNOWN")

    def test_submission_has_no_archive_or_execution_price_read(self):
        slot, decision, targets = isolated(self.sources, cash="0.01", goal=0, inactive=True)
        payload = table(targets, TARGETS)
        original = Path.read_bytes
        allowed = {SLOTS, DECISION, CHECKS, R20, R22, str((HERE/"manifest.json").relative_to(ROOT))}

        def permit(path):
            absolute = path.resolve()
            if absolute.is_relative_to(ROOT):
                name = str(absolute.relative_to(ROOT))
                self.assertIn(name, allowed)
            return original(path)

        with patch.object(Path, "read_bytes", permit):
            result = submit(ROOT, slot, decision, payload, digest(payload))
        self.assertEqual(result["orders_sha256"], digest(result["orders"]))
        self.assertEqual(result["packets_sha256"], digest(result["packets"]))
        self.assertIn(b"EXAMPLE-EXIT,2,-2,95.24,90.48", result["orders"])
        self.assertNotIn(b"EXAMPLE-01", result["orders"])

    def test_malformed_targets_and_missing_admitted_mark_refuse(self):
        slot, decision, targets = isolated(self.sources)
        payload = table(targets, TARGETS)
        broken = payload.replace(b"rule_status", b"rule_wrong", 1)
        with self.assertRaisesRegex(Refusal, "схема CSV"):
            submit(ROOT, slot, decision, broken, digest(broken))
        with self.assertRaisesRegex(Refusal, "отметок различается") as stopped:
            submit(ROOT, slot, replace(decision, marks=decision.marks[1:]), payload, digest(payload))
        self.assertEqual(stopped.exception.status, "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
