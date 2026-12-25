"""Авторские проверки порогов NAV и границы приема собственного счета"""

from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r33.results.sol_1"

from .controls import artificial
from .intake import prepare
from .limits import day_prices, required_nav
from .sources import FIRST, R33, Inputs, Refusal, digest, encode


ROOT = HERE.parents[4]


class ThresholdsAndIntake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = Inputs(ROOT)
        cls.h = artificial(cls.inputs, 7)
        cls.b = artificial(cls.inputs, 8)

    def test_zero_positions_do_not_require_prices(self):
        for positions in ((), (("A", 0),)):
            result = required_nav(positions, {})
            self.assertEqual((result.total_nav, result.single_nav, result.minimum_nav, result.tightest), (0, 0, 0, ()))

    def test_all_ties_at_the_individual_bound(self):
        result = required_nav((("B", 4), ("A", 2), ("C", 0)), {"A": "10", "B": "5"})
        self.assertEqual((result.equity, result.total_nav, result.single_nav), (40, 50, 200))
        self.assertEqual(result.tightest, ("A", "B"))

    def test_equality_at_both_caps_is_feasible(self):
        prices = {f"E{i}": "10.1" for i in range(8)}
        result = required_nav(((sid, 1) for sid in prices), prices)
        self.assertEqual(result.total_nav, Fraction(101))
        self.assertEqual(result.single_nav, Fraction(101))
        self.assertEqual(result.equity / result.minimum_nav, Fraction(4, 5))
        self.assertEqual(Fraction("10.1") / result.minimum_nav, Fraction(1, 10))

    def test_held_price_missing_is_unknown(self):
        with self.assertRaisesRegex(Refusal, "неизвестно цена") as refusal:
            required_nav((("A", 2),), {}, key=("H", FIRST))
        self.assertEqual(refusal.exception.status, "UNKNOWN")
        self.assertEqual(refusal.exception.key, ("H", FIRST, "A"))

    def test_unknown_position_does_not_become_zero(self):
        with self.assertRaises(Refusal) as refusal:
            required_nav((("A", None),), {})
        self.assertEqual(refusal.exception.status, "UNKNOWN")

    def test_day_documents_are_independently_pinned(self):
        pins = self.inputs.r29.rows(self.inputs.read(f"{R33}/inputs/february.csv"))
        stream = self.inputs.february.documents()
        date, events, prices = next(stream)
        with patch.object(Path, "read_bytes", side_effect=AssertionError("дневной расчет читал общий файл")):
            self.assertEqual(len(day_prices(date, events, prices, pins[0])), 22)
            with self.assertRaisesRegex(Refusal, "для документа событий"):
                day_prices(date, events+b"\n", prices, pins[0])
            with self.assertRaisesRegex(Refusal, "для документа цен"):
                day_prices(date, events, prices+b"\n", pins[0])
        stream.close()

    def test_own_prepares_only_a_pinned_packet(self):
        reader = Path.read_bytes

        def guarded(path):
            location = path.resolve()
            if location.is_relative_to(ROOT):
                rel = location.relative_to(ROOT).as_posix()
                self.assertNotIn("/pilot/nominal/", rel)
                self.assertNotIn(path.name, {"closes.csv", "fills.csv", "events.csv"})
            return reader(path)

        with (patch.object(Path, "read_bytes", guarded),
              patch.object(subprocess, "Popen", side_effect=AssertionError("запущен процесс"))):
            value = prepare(ROOT, **self.h.params())
        self.assertEqual(value.inventory, self.h.handoff.inventory)
        self.assertEqual(value.inventory_sha256, self.h.inventory_sha256)
        self.assertEqual(digest(value.packet.files["forecast.json"]), self.h.slot["forecast_sha256"])
        self.assertEqual((value.packet.model, value.packet.signal), ("H", "2020-02-28"))

    def test_outer_digest_is_checked_before_dependencies(self):
        with patch.object(Inputs, "__init__", side_effect=AssertionError("чтение до сверки счета")):
            with self.assertRaisesRegex(Refusal, "байтов закрытого счета"):
                prepare(ROOT, **replace(self.h, account_sha256="0"*64).params())

    def test_repinning_outer_bytes_does_not_replace_inner_sha(self):
        changed = dict(json.loads(self.h.account_bytes), cash="2")
        raw = encode(changed)
        with self.assertRaisesRegex(Refusal, "snapshot_hash_mismatch"):
            prepare(ROOT, **replace(self.h, account_bytes=raw, account_sha256=digest(raw)).params())

    def test_closed_account_cannot_move_between_books(self):
        previous = dict(self.h.handoff.previous, snapshot_sha256=self.b.handoff.previous["snapshot_sha256"])
        altered = replace(self.h, handoff=replace(self.h.handoff, previous=previous),
                          account_bytes=self.b.account_bytes, account_sha256=self.b.account_sha256)
        with self.assertRaisesRegex(Refusal, "счет другой книги"):
            prepare(ROOT, **altered.params())

    def test_old_inventory_does_not_admit_new_valuation(self):
        obj = self.h.handoff.decision
        value = self.inputs.ledger.text(Fraction(obj.state["nav_usd"])+1)
        changed = replace(self.h, handoff=replace(self.h.handoff, decision=replace(obj, state=dict(obj.state, nav_usd=value))))
        with self.assertRaisesRegex(Refusal, "nav_usd не совпадает"):
            prepare(ROOT, **changed.params())

    def test_february_scope_rejects_another_signal(self):
        with self.assertRaisesRegex(Refusal, "слот вне следующего сигнала"):
            prepare(ROOT, **replace(self.h, slot=self.inputs.schedule["10"]).params())


if __name__ == "__main__":
    unittest.main(verbosity=2)
