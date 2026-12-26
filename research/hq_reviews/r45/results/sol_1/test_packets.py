"""Проверки фиксации пакета и ценовых зависимостей"""

import csv
from fractions import Fraction as F
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r45.results.sol_1.packet import (
    K,
    KEY,
    PACKET_FIELDS,
    PRICE_FIELDS,
    book_hashes,
    price_dependency,
    verify_packets,
)
from research.hq_reviews.r45.results.sol_1.run import ACCOUNTS, PREFLIGHT, TICKETS, prepare_row, verified


def example(sid, held, target, change, limit, reserve):
    return dict(model="T", signal="2020-02-28", account_sha256="a" * 64, queue_sha256="b" * 64,
                targets_sha256="c" * 64, security_id=sid, held=str(held), target=str(target),
                change=str(change), limit_cents=str(limit), reserve_usd=reserve,
                required_exit="NO", submission="STOP")


def example_packet():
    return [
        example("A", 0, 5, 2, 100, "2.0006"),
        example("B", 0, 5, 3, 100, "3.0009"),
        example("Z", 4, 4, 0, "NOT_APPLICABLE", "0"),
    ]


class PacketTests(unittest.TestCase):
    def test_multiple_changes_with_unchanged_total_reserve_are_refused(self):
        fixed = example_packet()
        altered = [fixed[0] | {"change": "3", "reserve_usd": "3.0009"},
                   fixed[1] | {"change": "2", "reserve_usd": "2.0006"}, fixed[2]]
        self.assertEqual(sum(F(row["reserve_usd"]) for row in fixed), sum(F(row["reserve_usd"]) for row in altered))
        with self.assertRaisesRegex(ValueError, "хеш пакета"):
            verify_packets(altered, book_hashes(fixed))

    def test_missing_zero_row_and_duplicate_are_refused(self):
        fixed = example_packet()
        with self.assertRaisesRegex(ValueError, "хеш пакета"):
            verify_packets(fixed[:2], book_hashes(fixed))
        with self.assertRaisesRegex(ValueError, "повтор"):
            verify_packets([*fixed, fixed[0]], book_hashes(fixed))

    def test_stale_version_is_refused(self):
        fixed = example_packet()
        with self.assertRaisesRegex(ValueError, "хеш пакета"):
            verify_packets([fixed[0] | {"account_sha256": "d" * 64}, *fixed[1:]], book_hashes(fixed))
        gate = fixed[2]
        stale = gate | {"targets_sha256": "d" * 64, "mark_usd": "10", "active": "True"}
        with self.assertRaisesRegex(ValueError, "версия"):
            prepare_row(stale, gate, None)

    def test_row_and_field_order_and_equivalent_numbers(self):
        fixed = example_packet()
        reversed_rows = [dict(reversed(list(row.items()))) for row in reversed(fixed)]
        reversed_rows[2]["reserve_usd"] = "02.000600"
        reversed_rows[2]["held"] = "00"
        verify_packets(reversed_rows, book_hashes(fixed))

    def test_distinct_valuation_requirements(self):
        cases = (
            (example("BUY", 0, 5, 5, 100, "5.0015"), ("YES", "NO", "YES", "NOT_APPLICABLE")),
            (example("EXIT", 3, 0, -3, 100, "0"), ("YES", "YES", "NO", "NOT_APPLICABLE")),
            (example("SELL", 3, 1, -2, 100, "0"), ("YES", "YES", "YES", "NOT_APPLICABLE")),
            (example("HOLD", 3, 3, 0, "NOT_APPLICABLE", "0"), ("NO", "NOT_APPLICABLE", "NOT_APPLICABLE", "YES")),
            (example("ZERO", 0, 0, 0, "NOT_APPLICABLE", "0"), ("NO", "NOT_APPLICABLE", "NOT_APPLICABLE", "NO")),
        )
        for row, expected in cases:
            dep = price_dependency(row)
            self.assertEqual(tuple(dep[field] for field in PRICE_FIELDS[3:7]), expected)
            self.assertEqual(dep["price_reads"], "0")


def read_output(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def verify_saved(destination):
    test = unittest.TestCase()
    _, raw = verified(ROOT)
    expected = {tuple(r[field] for field in KEY): r
                for r in csv.DictReader(raw[TICKETS].decode().splitlines())}
    gates = {r["model"]: r for r in csv.DictReader(raw[PREFLIGHT].decode().splitlines())}
    packets = read_output(destination / "packets.csv")
    dependencies = read_output(destination / "price_dependencies.csv")
    hashes = read_output(destination / "packet_hashes.csv")
    lock = {(row["model"], row["signal"]): row["sha256"] for row in hashes}
    verify_packets(packets, lock)
    verify_packets(list(reversed(packets)), lock)
    test.assertEqual(len(hashes), len(lock))
    test.assertEqual(set(lock), {(model, gate["signal"]) for model, gate in gates.items()})

    by_key = {tuple(row[field] for field in KEY): row for row in packets}
    by_price = {tuple(row[field] for field in KEY): row for row in dependencies}
    test.assertEqual((len(packets), len(by_key), len(dependencies), len(by_price)), (59, 59, 59, 59))
    test.assertEqual(by_key.keys(), expected.keys())
    test.assertEqual(by_price.keys(), expected.keys())
    reserves = dict.fromkeys(gates, F())
    for key, row in by_key.items():
        ticket = expected[key]
        gate = gates[row["model"]]
        price = by_price[key]
        test.assertEqual(tuple(row), PACKET_FIELDS)
        test.assertEqual(tuple(price), PRICE_FIELDS)
        test.assertTrue(all(row[field] == ticket[field] == gate[field] for field in K))
        test.assertTrue(all(int(row[field]) == int(ticket[field]) for field in ("held", "target", "change")))
        held, change = int(row["held"]), int(row["change"])
        reserve = F()
        if change:
            mark = F(ticket["mark_usd"])
            cents = floor(105 * mark) if change > 0 else ceil(95 * mark)
            test.assertEqual(int(row["limit_cents"]), cents)
            if change > 0:
                reserve = change * F(cents, 100) * F(10003, 10000)
        else:
            test.assertEqual(row["limit_cents"], "NOT_APPLICABLE")
        exit_required = held > 0 and ticket["active"] == "False"
        if exit_required:
            test.assertEqual(change, -held)
        test.assertEqual(row["required_exit"], "YES" if exit_required else "NO")
        test.assertGreaterEqual(held + change, 0)
        test.assertEqual(row["submission"], "STOP")
        test.assertEqual(F(row["reserve_usd"]), reserve)
        test.assertEqual(price["limit_check"], "YES" if change else "NO")
        test.assertEqual(price["valuation_if_refused"],
                         ("YES" if held else "NO") if change else "NOT_APPLICABLE")
        test.assertEqual(price["valuation_if_filled"],
                         ("YES" if held + change else "NO") if change else "NOT_APPLICABLE")
        test.assertEqual(price["valuation_without_order"],
                         "NOT_APPLICABLE" if change else "YES" if held else "NO")
        test.assertEqual(price["price_reads"], "0")
        reserves[row["model"]] += reserve

    for model, gate in gates.items():
        account = json.loads(raw[ACCOUNTS[model]])
        test.assertEqual(reserves[model], F(gate["reserve_usd"]))
        test.assertEqual(F(account["cash"]) - reserves[model], F(gate["unused_usd"]))
        ordered = sorted((row for row in packets if row["model"] == model),
                         key=lambda row: (row["signal"], row["security_id"]))
        header = ",".join(PACKET_FIELDS)
        lines = [",".join(row[field] for field in PACKET_FIELDS) for row in ordered]
        expected_digest = sha256(("\n".join([header, *lines]) + "\n").encode("utf-8")).hexdigest()
        test.assertEqual(lock[model, gate["signal"]], expected_digest)
    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((receipt["rows"], receipt["nonzero"], receipt["required_exits"]), (59, 41, 11))
    test.assertEqual((receipt["price_reads"], receipt["authorization"], receipt["transition"], receipt["submission"]),
                     (0, "NOT_GRANTED", "STOP", "STOP"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PacketTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: verify_saved(destination),
                                               description="Сверка 59 строк и хешей трех книг"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
