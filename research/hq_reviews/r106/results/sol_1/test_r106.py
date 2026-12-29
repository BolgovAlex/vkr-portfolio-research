"""Авторские проверки префиксов, целых исходов и подготовленной ленты TEST."""

import csv
import inspect
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from itertools import product
from pathlib import Path

from prefix import prefix
from run import MANIFEST, PACKAGES, SIGNALS, run
from study import analyze, examples, margins, read_packets, summarize_mode, summarize_pairs


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def row(old, mark, sent, limit):
    return dict(old=old, mark=mark, sent=sent, limit=limit)


def problem(opening, rows):
    stock = sum(r["old"] * r["mark"] * 10_000 for r in rows.values())
    return dict(nav=opening + stock, opening=opening, rows=rows)


def slacks_from_outcomes(book, mode, accepted):
    """Проверка допустимых исполнений на малом примере отдельной формулой счета."""
    keys = sorted(book["rows"])
    rows = [book["rows"][key] for key in keys]
    choices = []
    for key, r in zip(keys, rows):
        sent, limit = r["sent"], r["limit"]
        if sent > 0:
            limit_prices = (1, limit)
            amounts = range(accepted.get(key, 0) + 1)
        elif sent < 0:
            limit_prices = (limit, limit + 11)
            amounts = (sent,) if mode == "II" else range(sent, 1)
        else:
            limit_prices = ()
            amounts = (0,)
        choices.append(
            [(q, p) for q in amounts for p in (limit_prices if q else (0,))]
        )
    worst80, worst10 = [], []
    for realization in product(*choices):
        cash, sales, stock, values = book["opening"], 0, 0, []
        for key, r, (quantity, mark) in zip(keys, rows, realization):
            cash -= max(quantity, 0) * (10_000 * mark + 3 * mark)
            sales += max(-quantity, 0) * (10_000 * mark - 3 * mark)
            value = (r["old"] + quantity) * r["mark"] * 10_000
            values.append((key, value))
            stock += value
        nav = cash + sales + stock
        worst80.append(8 * nav - 10 * stock)
        worst10.append(min((nav - 10 * value, key) for key, value in values))
    least, issue = min(worst10)
    return min(worst80), least, issue


class PrefixTest(unittest.TestCase):
    def test_isolated_import(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "prefix.py"
            shutil.copyfile(HERE / path.name, path)
            script = """
import importlib.util
import sys
spec = importlib.util.spec_from_file_location('r106_prefix', sys.argv[1])
module = importlib.util.module_from_spec(spec)
before = tuple(sys.path)
spec.loader.exec_module(module)
assert tuple(sys.path) == before
p = {"nav": 100_000_000, "opening": 100_000_000, "rows": {
    "B": {"old": 0, "mark": 100, "sent": 15, "limit": 100},
    "A": {"old": 0, "mark": 100, "sent": 5, "limit": 100},
}}
assert module.prefix(p,"I") == {"status":"CUT","keep":14,"buys":{"A":5,"B":9},"released":6_001_800}
"""
            subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(path)],
                cwd=temp, check=True, capture_output=True, text=True,
            )
        self.assertEqual(list(inspect.signature(prefix).parameters), ["problem", "mode"])

    def test_partial_row_ends_prefix_and_leaves_packet_unchanged(self):
        p = problem(100_000_000, {
            "C": row(0, 1, 1, 1), "B": row(0, 100, 15, 100), "A": row(0, 100, 5, 100),
        })
        old = deepcopy(p)
        actual = prefix(p, "I")
        self.assertEqual(actual, dict(status="CUT", keep=14, buys={"A": 5, "B": 9}, released=6_011_803))
        self.assertEqual(list(actual["buys"]), ["A", "B"])
        self.assertEqual(p, old)
        self.assertEqual(prefix(p, "II"), actual)

    def test_initial_and_nonzero_touch_and_zero_prefix(self):
        rows = {str(i): row(1, 1000, 0, None) for i in range(8)}
        p = problem(20_000_000, rows)
        self.assertEqual(margins(p, "I", {}), (0, 0, "0"))
        self.assertEqual(prefix(p, "I"), dict(status="FULL", keep=0, buys={}, released=0))
        p["rows"]["new"] = row(0, 100, 1, 100)
        self.assertEqual(prefix(p, "I"), dict(status="CUT", keep=0, buys={}, released=1_000_300))
        single = problem(10_000_300, {"A": row(0, 100, 2, 100)})
        actual = prefix(single, "I")
        self.assertEqual(actual, dict(status="CUT", keep=1, buys={"A": 1}, released=1_000_300))
        self.assertEqual(margins(single, "I", actual["buys"])[1], 0)

    def test_confirmed_sale_rescues_an_initial_violation(self):
        p = problem(80_000_000, {"A": row(2, 1000, -2, 999), "B": row(0, 100, 3, 100)})
        self.assertEqual(prefix(p, "I"), dict(status="STOP", keep=None, buys=None, released=None))
        self.assertEqual(prefix(p, "II"), dict(status="FULL", keep=3, buys={"B": 3}, released=0))

    def test_other_sale_can_cause_stop_without_buys(self):
        p = problem(80_000_000, {"A": row(1, 1000, 0, None), "B": row(1, 1000, -1, 1000)})
        for mode in ("I", "II"):
            with self.subTest(mode=mode):
                self.assertEqual(prefix(p, mode), dict(status="STOP", keep=None, buys=None, released=None))
                self.assertEqual(margins(p, mode, {})[1:], (-3000, "A"))

    def test_large_quantity_uses_direct_integer_bound(self):
        nav = 10**30
        proposed = nav // 10_003
        p = problem(nav, {"A": row(0, 1, proposed, 1)})
        keep = nav // 100_003
        self.assertEqual(prefix(p, "I"), dict(
            status="CUT", keep=keep, buys={"A": keep}, released=(proposed - keep) * 10_003,
        ))

    def test_input_errors_and_unknowns(self):
        valid = problem(100_000_000, {"A": row(0, 100, 5, 100)})
        for name, value in (("nav", None), ("rows", None), ("opening", None)):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                prefix(valid | {name: value}, "I")
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            prefix(valid | {"rows": {"A": row(0, 100, 5, None)}}, "I")
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            prefix(valid, None)
        invalid_rows = [
            row(True, 100, 0, None), row(0, 100.0, 5, 100), row(0, 100, True, 100),
            row(0, 100, 1, 99), row(1, 100, -1, 101), row(1, 100, -2, 100),
            row(0, 100, 0, 100), row(0, 100, 1, True),
        ]
        for r in invalid_rows:
            with self.subTest(row=r), self.assertRaisesRegex(ValueError, "^STOP"):
                prefix(valid | {"rows": {"A": r}}, "I")
        for patch in ({"nav": 100_000_001}, {"opening": True}, {"extra": 0}, {"rows": {}}):
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "^STOP"):
                prefix(valid | patch, "II")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            prefix(valid, "III")

    def test_sale_proceeds_cannot_fund_new_purchases(self):
        p = problem(1_000_299, {"A": row(1, 1000, -1, 1000), "B": row(0, 100, 1, 100)})
        for mode in ("I", "II"):
            with self.assertRaisesRegex(ValueError, "^STOP: полный резерв"):
                prefix(p, mode)

    def test_independent_ledger_at_proposed_frontiers(self):
        cases = [
            problem(52_006_000, {
                "A": row(2, 100, -1, 99), "B": row(1, 200, 3, 201),
                "C": row(1, 200, -1, 199), "D": row(0, 250, 2, 250),
            }),
            problem(21_000_000, {"A": row(2, 160, -2, 130), "B": row(0, 150, 3, 151)}),
            problem(8_000_000, {"B": row(0, 100, 1, 101), "A": row(0, 60, 2, 60)}),
            problem(80_000_000, {"A": row(1, 1000, 0, None), "B": row(1, 1000, -1, 1000)}),
        ]
        for book, mode in product(cases, ("I", "II")):
            answer = prefix(book, mode)
            accepted = answer["buys"] or {}
            actual = slacks_from_outcomes(book, mode, accepted)
            self.assertEqual(actual, margins(book, mode, accepted))
            if answer["status"] == "STOP":
                self.assertLess(min(actual[:2]), 0)
                continue
            self.assertGreaterEqual(min(actual[:2]), 0)
            if answer["status"] == "CUT":
                key = next(k for k, r in sorted(book["rows"].items()) if r["sent"] > accepted.get(k, 0))
                next_prefix = accepted | {key: accepted.get(key, 0) + 1}
                actual_next = slacks_from_outcomes(book, mode, next_prefix)
                self.assertEqual(actual_next, margins(book, mode, next_prefix))
                self.assertLess(min(actual_next[:2]), 0)


class TapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packets, cls.controls, cls.active = read_packets(REPO / PACKAGES, REPO / SIGNALS)
        cls.details, cls.pairs = analyze(cls.packets, cls.controls)

    def test_all_saved_packages_and_mode_nesting(self):
        self.assertEqual((len(self.details), len(self.pairs)), (3600, 1800))
        first_mode = summarize_mode([r for r in self.details if r["mode"] == "I"])
        second_mode = summarize_mode([r for r in self.details if r["mode"] == "II"])
        self.assertEqual((first_mode["full"], first_mode["cut"], first_mode["stop"]), (3, 639, 1158))
        self.assertEqual((second_mode["full"], second_mode["cut"], second_mode["stop"]), (916, 668, 216))
        self.assertEqual(first_mode["next_limits"], {"80_ONLY": 597, "10_ONLY": 41, "BOTH": 1})
        self.assertEqual(second_mode["next_limits"], {"10_ONLY": 668})
        matched = summarize_pairs(self.pairs)
        self.assertEqual((matched["comparable"], matched["rescued"], matched["both_stop"]), (642, 942, 216))
        self.assertEqual((matched["comparable_additional_shares"], matched["rescued_shares"]), (240620, 680515))
        self.assertEqual(matched["comparable_additional_reserve"], 10_041_518_402_055)

    def test_markowitz_boundary_and_removing_confirmation(self):
        _, (example, rescue) = examples(self.packets, self.active, self.details, self.pairs)
        self.assertEqual((example["step"], rescue["step"]), (3, 8))
        self.assertEqual((example["I"]["keep"], example["II"]["keep"]), (749, 1112))
        self.assertEqual((example["I"]["s80"], example["I"]["next80"], example["I"]["next_key"]),
                         (81_422_784, -80_196_000, "T013"))
        self.assertEqual(example["replayed_II_prefix_in_I"]["s80"], -58_586_195_808)
        self.assertTrue(all(r["s80_if_only_confirmed"] > 0 and r["s10_if_only_confirmed"] > 0
                            for r in example["per_sale"]))
        self.assertEqual((rescue["I"]["status"], rescue["II"]["keep"]), ("STOP", 702))

    def test_packet_in_isolation_and_csv_stop_fields(self):
        key = ("M", 3)
        rows, pairs = analyze({key: self.packets[key]}, {key: self.controls[key]})
        expected_rows = [r for r in self.details if (r["model"], r["step"]) == key]
        expected_pairs = [r for r in self.pairs if (r["model"], r["step"]) == key]
        self.assertEqual((rows, pairs), (expected_rows, expected_pairs))
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(run(REPO, out), 0)
            file = io.StringIO((out / "prefixes.csv").read_text(encoding="utf-8"))
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, ["model", "step", "mode", "status", "keep", "released"])
            for r in reader:
                self.assertEqual(r["status"] == "STOP", r["keep"] == r["released"] == "")

    def test_missing_current_input_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / MANIFEST.parent).mkdir(parents=True)
            shutil.copyfile(REPO / MANIFEST, root / MANIFEST)
            out = root / "output"
            self.assertEqual(run(root, out), 2)
            result = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertFalse((out / "prefixes.csv").exists())


if __name__ == "__main__":
    unittest.main()
