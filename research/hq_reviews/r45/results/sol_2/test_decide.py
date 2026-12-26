"""Авторские проверки допуска R45 на закрепленной структуре входов."""

from copy import deepcopy
from decimal import Decimal
import csv
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r45.results.sol_2 import run as sol2


def csv_rows(payload, relative):
    return list(csv.DictReader(io.StringIO(payload[relative].decode("utf-8"), newline="")))


class DecideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, payload = sol2._verified_inputs(ROOT)
        tickets = csv_rows(payload, f"{sol2.HQ}/r43/inputs/tickets.csv")
        terms = {(row["model"], row["security_id"]): row for row in
                 csv_rows(payload, f"{sol2.HQ}/r43/results/sol_4/output/prices.csv")}
        cls.packets = []
        for row in tickets:
            term = terms.get((row["model"], row["security_id"]))
            change = int(row["change"])
            limit = Decimal(term["limit_usd"]) if term else None
            reserve = change * limit * Decimal("1.0003") if change > 0 else Decimal(0)
            cls.packets.append(dict(
                **{field: row[field] for field in sol2.K},
                **{field: row[field] for field in ("security_id", "held", "target", "change")},
                limit_cents=str(int(100 * limit)) if term else "NOT_APPLICABLE",
                reserve_usd=format(reserve, "f"),
                required_exit="YES" if row["active"] == "False" and int(row["held"]) else "NO",
                submission="STOP",
            ))

        cls.rights = [{
            **{field: row[field] for field in sol2.RIGHT_FIELDS if field != "blocks_transition"},
            "blocks_transition": "YES" if row["action"] == "STOP" else "NO",
        } for row in csv_rows(payload, f"{sol2.HQ}/r43/results/sol_3/output/rights.csv")]

        positions = {
            model: dict(json.loads(payload[filename])["positions"])
            for model, filename in sol2.ACCOUNTS.items()
        }
        cls.requests = []
        for row in csv_rows(payload, f"{sol2.HQ}/r44/inputs/conditions.csv"):
            sid = row["security_id"]
            held = sorted(model for model, shares in positions.items() if shares.get(sid, 0) > 0)
            cls.requests.append(dict(
                security_id=sid, signal="2020-02-28", order_books=row["order_books"],
                held_books="|".join(held) or "NONE", required_books=row["valuation_or_order_books"],
                source_status="NOT_REQUESTED", price_reads="0",
            ))

    def setUp(self):
        self.packet = deepcopy((self.packets, self.rights, self.requests))

    def assert_rejected(self, reason):
        before = deepcopy(self.packet)
        with patch.object(sol2, "_project", side_effect=AssertionError("partial output")) as project:
            with self.assertRaisesRegex(ValueError, reason):
                sol2.decide(ROOT, *self.packet)
            project.assert_not_called()
        self.assertEqual(self.packet, before)

    def test_structure_and_exact_stop_statuses(self):
        self.assertEqual(tuple(map(len, self.packet)), (59, 18, 19))
        self.assertEqual(sum(row["change"] == "0" for row in self.packets), 18)
        rows = sol2.decide(ROOT, *self.packet)
        self.assertEqual(len(rows), 3)
        expected = {
            "H": ("20", "13", "18", "40147.790725"),
            "B": ("19", "14", "14", "53560.833431"),
            "M": ("20", "14", "18", "40154.312681"),
        }
        self.assertEqual({row["model"] for row in rows}, expected.keys())
        for row in rows:
            self.assertEqual(tuple(row), sol2.OUTPUT_FIELDS)
            self.assertEqual(tuple(row[key] for key in ("rows", "changes", "price_keys", "reserve_usd")), expected[row["model"]])
            self.assertEqual((row["rights"], row["blocking_rights"]), ("6", "1"))
            self.assertEqual(tuple(row[key] for key in sol2.STATUS_FIELDS),
                             ("STRICT", "UNKNOWN", "NOT_GRANTED", "STOP", "STOP", "0"))
        self.assertEqual(self.packet, (self.packets, self.rights, self.requests))

    def test_blockers_that_persist_after_fe(self):
        _, blockers = sol2._check(sol2._reference(ROOT), *self.packet)
        self.assertEqual(len(blockers), 12)
        for model in sol2.MODELS:
            reasons = {row["reason"]: row for row in blockers if row["model"] == model}
            self.assertEqual(reasons["FE_NONSESSION"]["persists_after_fe"], "NO")
            self.assertEqual(reasons["FE_NONSESSION"]["planned_date"], "2020-03-01")
            self.assertEqual({
                reason: row["status"] for reason, row in reasons.items() if row["persists_after_fe"] == "YES"
            }, {"EVENT_COVERAGE": "UNKNOWN", "AUTHORIZATION": "NOT_GRANTED", "NEW_OBSERVATION_BUDGET": "0"})
            if model == "B":
                self.assertEqual(reasons["FE_NONSESSION"]["amount_usd"], "0")

    def test_no_price_source_may_be_called(self):
        pins_path = sol2.HERE / "input_pins.json"
        pins = json.loads(pins_path.read_text(encoding="utf-8"))["files"]
        allowed = {ROOT / name for name in pins} | {pins_path}
        real_open = Path.open
        seen = set()

        def sealed_open(path, *args, **kwargs):
            if path not in allowed:
                raise AssertionError(f"unlisted source: {path.name}")
            seen.add(path)
            return real_open(path, *args, **kwargs)

        with (
            patch.object(Path, "open", autospec=True, side_effect=sealed_open),
            patch.object(socket, "socket", side_effect=AssertionError("network source")) as network,
            patch.object(subprocess, "Popen", side_effect=AssertionError("external reader")) as reader,
        ):
            rows = sol2.decide(ROOT, *self.packet)
            self.assertTrue(all(row["price_reads"] == "0" for row in rows))
            self.packet[2][-1]["price_reads"] = "1"
            with self.assertRaisesRegex(ValueError, "requests price_reads differs"):
                sol2.decide(ROOT, *self.packet)
            network.assert_not_called()
            reader.assert_not_called()
        self.assertEqual(seen, allowed)

    def test_zero_change_packet_is_mandatory(self):
        packets = self.packet[0]
        zero = next(row for row in packets if row["change"] == "0")
        packets.remove(zero)
        self.assert_rejected("packets keys: missing=1")

    def test_zero_fe_is_mandatory_and_blocks(self):
        rights = self.packet[1]
        fe = next(row for row in rights if row["model"] == "B" and row["blocks_transition"] == "YES")
        self.assertEqual(Decimal(fe["amount_usd"]), 0)
        rights.remove(fe)
        self.assert_rejected("rights keys: missing=1")
        rights.append(fe)
        fe["blocks_transition"] = "NO"
        self.assert_rejected("rights blocks_transition differs")

    def test_holding_without_order_still_requires_price_key(self):
        requests = self.packet[2]
        price = next(row for row in requests if set(row["held_books"].split("|")) - set(row["order_books"].split("|")) - {"NONE"})
        lost = (set(price["held_books"].split("|")) - set(price["order_books"].split("|")) - {"NONE"}).pop()
        for field in ("held_books", "required_books"):
            books = [book for book in price[field].split("|") if book != lost]
            price[field] = "|".join(books) or "NONE"
        self.assert_rejected("requests held_books differs")

    def test_duplicate_at_full_cardinality(self):
        for index, label in enumerate(("packets", "rights", "requests")):
            with self.subTest(table=label):
                self.packet = deepcopy((self.packets, self.rights, self.requests))
                self.packet[index][-1] = self.packet[index][0].copy()
                self.assert_rejected(f"{label} duplicate or empty key")

    def test_old_or_foreign_version_is_refused(self):
        for index, label, version in ((0, "packets", "targets_sha256"), (1, "rights", "queue_sha256")):
            with self.subTest(table=label):
                self.packet = deepcopy((self.packets, self.rights, self.requests))
                b = next(row for row in self.packet[index] if row["model"] == "B")
                h = next(row for row in self.packet[index] if row["model"] == "H")
                b[version] = h[version]
                self.assert_rejected(f"{label} keys")

    def test_compensating_reserve_changes_are_refused(self):
        a, b = [row for row in self.packet[0] if row["model"] == "H" and int(row["change"]) > 0][:2]
        a["reserve_usd"] = format(Decimal(a["reserve_usd"]) + 1, "f")
        b["reserve_usd"] = format(Decimal(b["reserve_usd"]) - 1, "f")
        self.assert_rejected("packets reserve_usd differs")

    def test_last_row_cannot_substitute_a_price(self):
        row = self.packet[2][-1]
        row["source_status"] = "MARKET"
        self.assert_rejected("requests source_status differs")
        row["source_status"] = "NOT_REQUESTED"
        row["price_usd"] = "1.00"
        self.assert_rejected("requests row has invalid fields")

    def test_submission_and_actual_cash_statuses_are_fixed(self):
        self.packet[0][0]["submission"] = "GRANTED"
        self.assert_rejected("packets submission differs")
        self.packet[0][0]["submission"] = "STOP"
        self.packet[1][0]["actual_available"] = "YES"
        self.assert_rejected("rights actual_available differs")

    def test_reorder_gives_same_structure(self):
        expected = sol2.decide(ROOT, *self.packet)
        for rows in self.packet:
            rows.reverse()
        self.assertEqual(sol2.decide(ROOT, *self.packet), expected)

    def test_modified_control_or_permission_leaves_output_absent(self):
        pins = json.loads((sol2.HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in pins:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            for name, old, substitute in (
                ("ledger.csv", b"SYNTHETIC_ONLY", b"MARKET_OBSERVED"),
                ("request.json", b"NOT_GRANTED", b"GRANTED"),
            ):
                with self.subTest(name=name):
                    target = root / sol2.INPUTS / name
                    original = target.read_bytes()
                    self.assertIn(old, original)
                    target.write_bytes(original.replace(old, substitute, 1))
                    output = root / "out"
                    with self.assertRaisesRegex(ValueError, "input_hash"):
                        sol2.run(root, output)
                    self.assertFalse(output.exists())
                    target.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
