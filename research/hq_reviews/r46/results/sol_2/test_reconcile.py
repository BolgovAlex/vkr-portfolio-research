"""Авторская сверка всех счетов и проверка отказа до сборки балансов."""

from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r46.results.sol_2 import run, scenarios


class ReconcileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = scenarios.load(ROOT)

    def setUp(self):
        self.packets = deepcopy(self.tables[scenarios.PACKETS])
        self.slices = deepcopy(self.tables[scenarios.SLICES])

    def assert_rejected(self, reason):
        before_packets, before_slices = deepcopy((self.packets, self.slices))
        with patch.object(run, "_account", side_effect=AssertionError("partial balance")) as account:
            with self.assertRaisesRegex(ValueError, reason):
                run.reconcile(ROOT, self.slices, packets=self.packets)
            account.assert_not_called()
        self.assertEqual(self.packets, before_packets)
        self.assertEqual(self.slices, before_slices)

    def test_exact_independent_accounts_and_mark_decomposition(self):
        result = run.reconcile(ROOT, self.slices, packets=self.packets)
        self.assertEqual(tuple(map(len, (result.accounts, result.positions, result.mark_delta))), (21, 413, 21))
        self.assertEqual(self.packets, self.tables[scenarios.PACKETS])
        self.assertEqual(self.slices, self.tables[scenarios.SLICES])
        tickets = {(r["model"], r["security_id"]): r for r in self.tables[scenarios.TICKETS]}
        ready = {r["model"]: r for r in self.tables[scenarios.READINESS]}
        mark = {r["model"]: r for r in self.tables[scenarios.MARK]}
        deltas = {(r["case"], r["model"]): r for r in result.mark_delta}
        positions = {(r["case"], r["model"], r["security_id"]): r for r in result.positions}
        rate = Decimal("0.0003")
        slices = defaultdict(list)
        for row in self.slices:
            slices[row["case"], row["model"]].append(row)

        for row in result.accounts:
            case, model = row["case"], row["model"]
            book = {sid: t for (owner, sid), t in tickets.items() if owner == model}
            filled = Counter()
            buy = sell = fee = cost = at_mark_fee = Decimal(0)
            for part in slices[case, model]:
                sid = part["security_id"]
                shares = int(part["signed_qty"])
                volume_price = Decimal(part["price_cents"]) / 100
                signal_price = Decimal(book[sid]["mark_usd"])
                gross = abs(shares) * volume_price
                if shares > 0:
                    buy += gross * (1 + rate)
                elif shares < 0:
                    sell += gross * (1 - rate)
                fee += gross * rate
                cost += shares * (volume_price - signal_price)
                at_mark_fee += abs(shares) * signal_price * rate
                filled[sid] += shares

            value = {}
            initial_equity = Decimal(0)
            failed = 0
            unchanged = 0
            for sid, ticket in book.items():
                detail = positions[case, model, sid]
                held = int(ticket["held"])
                signal = Decimal(ticket["mark_usd"])
                after = held + filled[sid]
                value[sid] = after * signal
                initial_equity += held * signal
                self.assertEqual(int(detail["after"]), after)
                self.assertEqual(Decimal(detail["value_usd"]), value[sid])
                if held and int(ticket["change"]) == 0:
                    self.assertEqual((detail["filled_signed"], detail["after"]), ("0", ticket["held"]))
                    unchanged += 1
                failed += ticket["active"] == "False" and held > 0 and after > 0

            cash = Decimal(ready[model]["cash_usd"]) - buy
            rights = Decimal(ready[model]["rights_usd"])
            equity = sum(value.values())
            nav = cash + sell + rights + equity
            nav_before = Decimal(ready[model]["cash_usd"]) + rights + initial_equity
            self.assertEqual(nav, nav_before - cost - fee)
            for field, expected in {
                "cash_usd": cash, "sales_due_usd": sell, "rights_usd": rights,
                "equity_usd": equity, "fees_usd": fee, "nav_usd": nav,
                "slack80_usd": Decimal("0.8") * nav - equity,
                "slack10_usd": Decimal("0.1") * nav - max(value.values()),
            }.items():
                self.assertEqual(Decimal(row[field]), expected, (case, model, field))
            self.assertEqual(int(row["failed_exits"]), failed)
            self.assertEqual(unchanged, int(ready[model]["held_without_order"]))
            self.assertEqual(row["tightest"], "|".join(sorted(sid for sid, amount in value.items() if amount == max(value.values()))))
            self.assertEqual(row["scope"], "SYNTHETIC_ONLY")

            difference = deltas[case, model]
            saved = Decimal(mark[model]["fees_usd"]) - at_mark_fee
            price_effect = -cost - (fee - at_mark_fee)
            self.assertEqual(Decimal(difference["unfilled_fee_saving_usd"]), saved)
            self.assertEqual(Decimal(difference["filled_price_effect_usd"]), price_effect)
            self.assertEqual(Decimal(difference["nav_delta_usd"]), price_effect + saved)
            self.assertEqual(Decimal(difference["nav_delta_usd"]), nav - Decimal(mark[model]["nav_usd"]))

    def test_duplicate_level_refuses_before_balances(self):
        self.slices[-1] = self.slices[0].copy()
        self.assert_rejected("duplicate slice level")

    def test_wrong_price_at_last_unfilled_level(self):
        row = next(row for row in reversed(self.slices) if row["signed_qty"] == "0")
        row["price_cents"] = str(int(row["price_cents"]) + 1)
        self.assert_rejected("slice price differs from depth")

    def test_dropped_last_holding_without_order(self):
        row = next(row for row in reversed(self.packets) if int(row["held"]) > 0 and row["change"] == "0")
        self.packets.remove(row)
        self.assert_rejected("packets keys: missing=1")

    def test_absence_of_zero_level_is_refused(self):
        row = next(row for row in self.slices if row["signed_qty"] == "0")
        self.slices.remove(row)
        self.assert_rejected("slices keys: missing=1")

    def test_slice_cannot_exceed_level_volume(self):
        row = next(row for row in self.slices if int(row["signed_qty"]) > 0)
        level = next(level for level in self.tables[scenarios.DEPTH] if all(
            level[field] == row[field] for field in ("case", "security_id", "level")
        ))
        row["signed_qty"] = str(int(level["ask_qty"]) + 1)
        self.assert_rejected("slice exceeds level volume")

    def test_gap_before_later_execution(self):
        rows = defaultdict(list)
        for row in self.slices:
            if row["signed_qty"] != "0":
                rows[row["case"], row["model"], row["security_id"]].append(row)
        head = min(next(steps for steps in rows.values() if len(steps) > 1), key=lambda r: int(r["level"]))
        signed = int(head["signed_qty"])
        head["signed_qty"] = str(signed - (1 if signed > 0 else -1))
        self.assert_rejected("gap before an executed level")

    def test_shared_snapshot_is_available_separately_to_alternative_books(self):
        sid = "CUSIP.00206R102"
        depth = next(row for row in self.tables[scenarios.DEPTH]
                     if (row["case"], row["security_id"], row["level"]) == ("DENSE", sid, "1"))
        used = [int(row["signed_qty"]) for row in self.slices
                if (row["case"], row["security_id"], row["level"]) == ("DENSE", sid, "1")]
        self.assertGreater(sum(used), int(depth["ask_qty"]))
        self.assertLessEqual(max(used), int(depth["ask_qty"]))
        result = run.reconcile(ROOT, self.slices, packets=self.packets)
        self.assertEqual(len(result.accounts), 21)

    def test_limit_touch_passes_and_next_level_is_refused(self):
        terms = {row["security_id"]: row for row in self.tables[scenarios.CONDITIONS]}
        edge = next(row for row in self.slices if (
            row["case"] == "EDGE" and row["signed_qty"] != "0"
            and row["price_cents"] == terms[row["security_id"]]["limit_cents"]
        ))
        run.reconcile(ROOT, self.slices, packets=self.packets)
        last = next(row for row in self.slices if (
            (row["case"], row["model"], row["security_id"]) == (edge["case"], edge["model"], edge["security_id"])
            and row["level"] == "4"
        ))
        last["signed_qty"] = "1" if int(edge["signed_qty"]) > 0 else "-1"
        self.assert_rejected("slice side or limit differs")

    def test_scope_and_order(self):
        first = run.reconcile(ROOT, self.slices, packets=self.packets)
        self.slices.reverse()
        self.packets.reverse()
        self.assertEqual(run.reconcile(ROOT, self.slices, packets=self.packets), first)
        self.slices[-1]["scope"] = "MARKET"
        self.assert_rejected("invalid slice fields or scope")

    def test_corrupted_pinned_table_writes_no_output(self):
        pins = json.loads((scenarios.HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in pins:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            with (root / scenarios.SLICES).open("ab") as stream:
                stream.write(b"\n")
            out = root / "out"
            with self.assertRaisesRegex(ValueError, "input_hash"):
                run.run(root, out)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
