"""Авторская сверка пяти искусственных случаев и отдельного STRICT."""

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

from research.hq_reviews.r44.results.sol_2 import baseline, run as sol2


def decimal_fraction(raw):
    numerator, separator, denominator = raw.partition("/")
    return Decimal(numerator) / Decimal(denominator) if separator else Decimal(numerator)


class ReconcileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files = baseline.PinnedInputs(ROOT)
        books = {row["model"]: row for row in files.rows(baseline.PREFLIGHT)}
        tickets = files.rows(baseline.TICKETS)
        synthetic = {(row["case"], row["security_id"]): row for row in files.rows(baseline.SYNTHETIC)}
        next_nav = {row["model"]: Decimal(row["nav_usd"]) for row in files.rows(baseline.NAV_BEFORE)}
        queue = files.rows(baseline.QUEUE)
        balances = {(row["model"], row["mode"]): row for row in files.rows(baseline.BALANCES)}
        fe_keys = {
            row["model"]: (row["security_id"], row["origin"])
            for row in queue if row["mode"] == "STRICT" and row["action"] == "STOP"
        }

        fills = []
        for (case, sid), quote in synthetic.items():
            cents = int(quote["close_cents"])
            for order in tickets:
                change = int(order["change"])
                if order["security_id"] != sid or change == 0:
                    continue
                side_case = "BUY_ONLY" if change > 0 else "SELL_ONLY"
                filled = change if case in ("MARK", "TOUCH", side_case) else 0
                gross = Decimal(abs(filled) * cents) / 100
                fills.append(dict(
                    **{field: order[field] for field in baseline.K}, case=case, security_id=sid,
                    close_cents=str(cents), filled_signed=str(filled), gross_usd=format(gross, "f"),
                    fee_usd=format(gross * Decimal("0.0003"), "f"), scope=quote["scope"],
                ))

        transfers = []
        for row in queue:
            model, mode = row["model"], row["mode"]
            if (row["security_id"], row["origin"]) != fe_keys[model]:
                continue
            transfers.append(dict(
                **{field: books[model][field] for field in baseline.K},
                **{field: row[field] for field in (
                    "mode", "security_id", "origin", "action", "amount_usd",
                    "credit_close_usd", "available_today_usd", "available_next_usd",
                )},
                rights_after_usd=balances[model, mode]["rights_after_usd"], scope="SYNTHETIC_ONLY",
            ))

        cls.fills, cls.transfers = fills, transfers
        cls.books, cls.tickets, cls.synthetic, cls.next_nav = books, tickets, synthetic, next_nav
        cls.cash = {
            model: decimal_fraction(json.loads(files.read(f"{baseline.HQ}/r34/inputs/{model}.account.json"))["cash"])
            for model in books
        }

    def setUp(self):
        self.packet = deepcopy((self.fills, self.transfers))

    def assert_rejected(self, reason):
        before = deepcopy(self.packet)
        with patch.object(sol2, "_activity", side_effect=AssertionError("partial accounting")) as compute:
            with self.assertRaisesRegex(ValueError, reason):
                sol2.reconcile(ROOT, *self.packet)
            compute.assert_not_called()
        self.assertEqual(self.packet, before)

    def test_strict_has_no_price_or_fill_source(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in (baseline.PREFLIGHT, baseline.QUEUE, baseline.BALANCES):
                copy = root / name
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_bytes((ROOT / name).read_bytes())
            with (
                patch.object(sol2, "synthetic_prices", side_effect=AssertionError("price source")) as source,
                patch.object(sol2, "_accept", side_effect=AssertionError("fill input")) as packet,
            ):
                rows = sol2.strict(root)
            source.assert_not_called()
            packet.assert_not_called()
        self.assertEqual({row["model"] for row in rows}, {"H", "B", "M"})
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(
                tuple(row[field] for field in ("mode", "case", "status", "submission", "scope")),
                ("STRICT", "NOT_RUN", "STOP", "STOP", "SYNTHETIC_ONLY"),
            )
            self.assertTrue(all(row[field] == "UNKNOWN" for field in sol2.MONEY_FIELDS))

    def test_total_ledger_against_independent_revaluation(self):
        self.assertEqual((len(self.fills), len(self.transfers)), (205, 9))
        rows = sol2.reconcile(ROOT, *self.packet)
        self.assertEqual(rows[:3], sol2.strict(ROOT))
        self.assertEqual(len(rows), 33)
        self.assertEqual(self.packet, (self.fills, self.transfers))
        result = {(row["case"], row["model"], row["mode"]): row for row in rows[3:]}
        self.assertEqual(result.keys(), {
            (case, model, mode) for case in baseline.CASES for model in self.books
            for mode in ("KEEP", "PLAN_CLOSE")
        })
        transfer_index = {(row["model"], row["mode"]): row for row in self.transfers}
        for case in baseline.CASES:
            for model in self.books:
                fills = [f for f in self.fills if f["model"] == model and f["case"] == case]
                buys = sum(
                    Decimal(f["gross_usd"]) + Decimal(f["fee_usd"])
                    for f in fills if int(f["filled_signed"]) > 0
                )
                sales = sum(
                    Decimal(f["gross_usd"]) - Decimal(f["fee_usd"])
                    for f in fills if int(f["filled_signed"]) < 0
                )
                fees = sum(Decimal(f["fee_usd"]) for f in fills)
                revaluation = sum(
                    int(t["held"]) * (
                        Decimal(self.synthetic[case, t["security_id"]]["close_cents"]) / 100
                        - Decimal(t["mark_usd"])
                    )
                    for t in self.tickets if t["model"] == model and int(t["held"])
                )
                expected_nav = self.next_nav[model] + revaluation - fees
                for mode in ("KEEP", "PLAN_CLOSE"):
                    row = result[case, model, mode]
                    transfer = transfer_index[model, mode]
                    self.assertEqual(Decimal(row["nav_usd"]), expected_nav)
                    self.assertEqual(Decimal(row["unsettled_usd"]), sales)
                    self.assertEqual(Decimal(row["fees_usd"]), fees)
                    self.assertEqual(Decimal(row["rights_usd"]), Decimal(transfer["rights_after_usd"]))
                    self.assertEqual(
                        Decimal(row["cash_close_usd"]), self.cash[model] - buys + Decimal(transfer["credit_close_usd"]),
                    )
                    self.assertEqual((row["status"], row["submission"], row["scope"]),
                                     ("CONDITIONAL", "STOP", "SYNTHETIC_ONLY"))

                keep, plan = result[case, model, "KEEP"], result[case, model, "PLAN_CLOSE"]
                self.assertEqual(keep["nav_usd"], plan["nav_usd"])
                if case in ("TOUCH", "BUY_ONLY"):
                    self.assertEqual(Decimal(keep["cash_close_usd"]), Decimal(self.books[model]["unused_usd"]))
                if case in ("NONE", "SELL_ONLY"):
                    self.assertEqual(Decimal(keep["cash_close_usd"]), self.cash[model])
                if case == "NONE":
                    self.assertEqual((keep["unsettled_usd"], keep["fees_usd"]), ("0", "0"))
                if case == "SELL_ONLY":
                    self.assertGreater(Decimal(keep["unsettled_usd"]), 0)

    def test_purchases_cannot_use_unsettled_sales(self):
        prepared = sol2._prepare(ROOT)
        book = prepared.books["H"]
        fills = {(row["model"], row["case"], row["security_id"]): row.copy() for row in self.fills}
        case = "MARK"
        buy = next(row for (model, key_case, _), row in fills.items()
                   if (model, key_case) == ("H", case) and int(row["filled_signed"]) > 0)
        buy["gross_usd"] = str(self.cash["H"] + Decimal("0.01"))
        with self.assertRaisesRegex(ValueError, "opening reserve"):
            sol2._activity(book, case, fills, prepared.prices)

    def test_last_fee_refuses_before_accounting(self):
        row = self.packet[0][-1]
        row["fee_usd"] = format(Decimal(row["fee_usd"]) + Decimal("0.000003"), "f")
        self.assert_rejected("fills fee_usd differs")

    def test_last_rights_total_refuses_before_accounting(self):
        row = self.packet[1].pop()
        row["rights_after_usd"] = "999"
        self.packet[1].append(row)
        self.assert_rejected("transfers rights_after_usd differs")

    def test_coordinated_omission_in_all_five_cases(self):
        fills = self.packet[0]
        key = fills[0]["model"], fills[0]["security_id"]
        fills[:] = [row for row in fills if (row["model"], row["security_id"]) != key]
        self.assert_rejected("fills keys: missing=5")

    def test_duplicate_with_complete_counts(self):
        for index, name in enumerate(("fills", "transfers")):
            with self.subTest(table=name):
                self.packet = deepcopy((self.fills, self.transfers))
                self.packet[index][-1] = self.packet[index][0].copy()
                self.assert_rejected(f"duplicate_or_empty_key: {name}")

    def test_price_outside_pinned_case_even_with_matching_arithmetic(self):
        row = next(r for r in self.packet[0] if r["case"] == "TOUCH" and int(r["filled_signed"]) > 0)
        cents = int(row["close_cents"]) + 1
        gross = Decimal(cents * int(row["filled_signed"])) / 100
        row.update(close_cents=str(cents), gross_usd=format(gross, "f"), fee_usd=format(gross * Decimal("0.0003"), "f"))
        self.assert_rejected("fills close_cents differs")

    def test_other_book_version_is_refused(self):
        for index, name in enumerate(("fills", "transfers")):
            with self.subTest(table=name):
                self.packet = deepcopy((self.fills, self.transfers))
                row = next(r for r in self.packet[index] if r["model"] == "B")
                row["account_sha256"] = self.books["H"]["account_sha256"]
                self.assert_rejected(f"{name} keys")

    def test_zero_fe_must_be_present_and_close_in_plan(self):
        transfers = self.packet[1]
        row = next(r for r in transfers if r["model"] == "B" and r["mode"] == "PLAN_CLOSE")
        self.assertEqual((row["action"], Decimal(row["amount_usd"])), ("CLOSE", 0))
        transfers.remove(row)
        self.assert_rejected("transfers keys: missing=1")
        transfers.append(row)
        row["action"] = "PRESERVE"
        self.assert_rejected("transfers action differs")

    def test_cannot_credit_fe_for_spending_today(self):
        h = next(r for r in self.packet[1] if r["model"] == "H" and r["mode"] == "PLAN_CLOSE")
        h["available_today_usd"] = h["credit_close_usd"]
        self.assert_rejected("transfers available_today_usd differs")

    def test_invalid_fills_scope_is_refused(self):
        self.packet[0][-1]["scope"] = "OBSERVED"
        self.assert_rejected("fills scope differs")

    def test_repeat_and_reorder_do_not_accumulate_any_posting(self):
        expected = sol2.reconcile(ROOT, *self.packet)
        self.assertEqual(sol2.reconcile(ROOT, *self.packet), expected)
        for rows in self.packet:
            rows.reverse()
        self.assertEqual(sol2.reconcile(ROOT, *self.packet), expected)


if __name__ == "__main__":
    unittest.main()
