"""Авторские пробы независимых исполнений и границ упорядоченных заявок."""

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

import comparison
from allocate import allocate
from run import MANIFEST, PACKAGES, PREFIXES, SIGNALS, run
from study import margins, order_counterexample, read_packets, sent_buys, study


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def row(old, mark, sent, limit):
    return dict(old=old, mark=mark, sent=sent, limit=limit)


def problem(opening, rows):
    stock = sum(r["old"] * r["mark"] * 10_000 for r in rows.values())
    return dict(nav=opening + stock, opening=opening, rows=rows)


def exhaustive_slacks(book, mode, accepted):
    """Независимый денежный расчет только для маленьких тестовых задач."""
    issues = sorted(book["rows"])
    rows = [book["rows"][key] for key in issues]
    allowed = []
    for key, r in zip(issues, rows):
        sent, limit = r["sent"], r["limit"]
        if sent > 0:
            prices = (1, limit)
            amounts = range(accepted.get(key, 0) + 1)
        elif sent < 0:
            prices = (limit, limit + 11)
            amounts = (sent,) if mode == "II" else range(sent, 1)
        else:
            prices = ()
            amounts = (0,)
        allowed.append([(q, p) for q in amounts for p in (prices if q else (0,))])
    lowest80, lowest10 = [], []
    for fills in product(*allowed):
        cash, sales, values = book["opening"], 0, {}
        for key, r, (quantity, fill_price) in zip(issues, rows, fills):
            gross = 10_000 * fill_price * abs(quantity)
            fee = 3 * fill_price * abs(quantity)
            if quantity > 0:
                cash -= gross + fee
            elif quantity < 0:
                sales += gross - fee
            values[key] = (r["old"] + quantity) * r["mark"] * 10_000
        stock = sum(values.values())
        nav = cash + sales + stock
        lowest80.append(8 * nav - 10 * stock)
        lowest10.append(min((nav - 10 * value, key) for key, value in values.items()))
    single, issue = min(lowest10)
    return min(lowest80), single, issue


def exhaustive_lex(book, mode):
    asked = sent_buys(book)
    best = None
    for quantities in product(*(range(n + 1) for n in asked.values())):
        choice = dict(zip(asked, quantities))
        s80, s10, issue = exhaustive_slacks(book, mode, choice)
        if (s80, s10, issue) != margins(book, mode, choice):
            raise AssertionError((book, mode, choice, s80, s10, issue))
        if min(s80, s10) >= 0:
            best = quantities if best is None else max(best, quantities)
    return None if best is None else {key: n for key, n in zip(asked, best) if n}


class AllocateTest(unittest.TestCase):
    def test_isolated_import_and_exact_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "allocate.py"
            shutil.copyfile(HERE / path.name, path)
            script = """
import importlib.util
import sys
spec = importlib.util.spec_from_file_location('r107_allocate', sys.argv[1])
module = importlib.util.module_from_spec(spec)
before = tuple(sys.path)
spec.loader.exec_module(module)
assert tuple(sys.path) == before
book = {"nav": 100_000_000, "opening": 100_000_000, "rows": {
    "B": {"old": 0, "mark": 100, "sent": 5, "limit": 100},
    "A": {"old": 0, "mark": 100, "sent": 15, "limit": 100},
}}
assert module.allocate(book,"I") == {"status":"CUT","keep":14,"buys":{"A":9,"B":5},"released":6_001_800}
"""
            subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(path)],
                cwd=temp, check=True, capture_output=True, text=True,
            )
        self.assertEqual(list(inspect.signature(allocate).parameters), ["problem", "mode"])

    def test_partial_and_skipped_rows_continue_without_mutation(self):
        p = problem(100_000_000, {
            "D": row(0, 100, 5, 100), "B": row(0, 100, 15, 100),
            "A": row(0, 2000, 1, 2000), "C": row(0, 100, 1, 100),
        })
        old = deepcopy(p)
        actual = allocate(p, "I")
        self.assertEqual(actual["buys"], {"B": 9, "C": 1, "D": 5})
        self.assertEqual(actual["released"], 26_007_800)
        self.assertEqual(list(actual["buys"]), ["B", "C", "D"])
        self.assertEqual(p, old)
        self.assertEqual(allocate(p, "II"), actual)
        p["rows"] = dict(reversed(p["rows"].items()))
        self.assertEqual(allocate(p, "I"), actual)

    def test_exact_touch_and_admissible_zero(self):
        single = problem(10_000_300, {"A": row(0, 100, 2, 100)})
        retained = allocate(single, "I")
        self.assertEqual(retained, dict(status="CUT", keep=1, buys={"A": 1}, released=1_000_300))
        self.assertEqual(margins(single, "I", retained["buys"])[1], 0)
        rows = {str(i): row(1, 1000, 0, None) for i in range(8)}
        at_limit = problem(20_000_000, rows)
        self.assertEqual(allocate(at_limit, "I"), dict(status="FULL", keep=0, buys={}, released=0))
        at_limit["rows"]["new"] = row(0, 100, 1, 100)
        self.assertEqual(allocate(at_limit, "I"), dict(status="CUT", keep=0, buys={}, released=1_000_300))

    def test_impassable_zero_and_confirmed_sale(self):
        p = problem(80_000_000, {"A": row(2, 1000, -2, 999), "B": row(0, 100, 3, 100)})
        self.assertEqual(allocate(p, "I"), dict(status="STOP", keep=None, buys=None, released=None))
        self.assertEqual(allocate(p, "II"), dict(status="FULL", keep=3, buys={"B": 3}, released=0))
        b = problem(80_000_000, {"A": row(1, 1000, 0, None), "B": row(1, 1000, -1, 1000)})
        for mode in ("I", "II"):
            self.assertEqual(allocate(b, mode), dict(status="STOP", keep=None, buys=None, released=None))
            self.assertEqual(margins(b, mode, {})[1:], (-3000, "A"))

    def test_brute_force_all_small_vectors(self):
        cases = [
            problem(5_000_000, {"A": row(0, 20, 4, 20), "B": row(0, 20, 2, 20)}),
            problem(3_006_000, {
                "A": row(2, 15, -1, 14), "B": row(1, 20, 3, 21),
                "C": row(1, 20, -1, 18), "D": row(0, 25, 2, 25),
            }),
            problem(1_000_000, {"A": row(2, 16, -2, 13), "B": row(0, 12, 3, 15)}),
            problem(20_000_000, {"A": row(0, 250, 1, 250), "B": row(0, 10, 4, 10)}),
            problem(80_000_000, {"A": row(1, 1000, 0, None), "B": row(1, 1000, -1, 1000)}),
        ]
        for p, mode in product(cases, ("I", "II")):
            with self.subTest(p=p, mode=mode):
                self.assertEqual(allocate(p, mode)["buys"], exhaustive_lex(p, mode))

    def test_reordering_keys_can_change_total_bought(self):
        rows = {f"T{i:03}": row(1, 750, 0, None) for i in range(10)}
        p = problem(25_000_000, rows | {"A": row(0, 400, 1, 400), "B": row(0, 100, 5, 100)})
        swapped = problem(25_000_000, rows | {"A": row(0, 100, 5, 100), "B": row(0, 400, 1, 400)})
        self.assertEqual(allocate(p, "I")["buys"], {"A": 1})
        self.assertEqual(allocate(swapped, "I")["buys"], {"A": 4})
        fixed, reversed_order, excess = order_counterexample()
        self.assertEqual((fixed["keep"], reversed_order["keep"], excess["keep"]), (1, 4, 5))
        self.assertEqual(fixed["reserve_micro"], reversed_order["reserve_micro"])
        self.assertLess(excess["s80"], 0)

    def test_direct_formula_handles_long_quantities(self):
        nav = 10**30
        proposed = nav // 10_003
        p = problem(nav, {"A": row(0, 1, proposed, 1)})
        keep = nav // 100_003
        self.assertEqual(allocate(p, "I"), dict(
            status="CUT", keep=keep, buys={"A": keep}, released=(proposed - keep) * 10_003,
        ))

    def test_stop_and_unknown_inputs_and_no_credit(self):
        p = problem(100_000_000, {"A": row(0, 100, 5, 100)})
        for name in ("nav", "opening", "rows"):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                allocate(p | {name: None}, "I")
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            allocate(p | {"rows": {"A": row(0, 100, 5, None)}}, "I")
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            allocate(p, None)
        invalid_rows = [
            row(True, 100, 0, None), row(0, 100.0, 5, 100), row(0, 100, True, 100),
            row(0, 100, 1, 99), row(1, 100, -1, 101), row(1, 100, -2, 100),
            row(0, 100, 0, 100), row(0, 100, 1, True),
        ]
        for r in invalid_rows:
            with self.subTest(row=r), self.assertRaisesRegex(ValueError, "^STOP"):
                allocate(p | {"rows": {"A": r}}, "I")
        for patch in ({"nav": 100_000_001}, {"extra": 0}, {"rows": {}}):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                allocate(p | patch, "II")
        credit = problem(1_000_299, {"A": row(1, 1000, -1, 1000), "B": row(0, 100, 1, 100)})
        with self.assertRaisesRegex(ValueError, "^STOP: полный резерв"):
            allocate(credit, "II")


class FrozenTapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packets, cls.controls, cls.active = read_packets(REPO / PACKAGES, REPO / SIGNALS)
        cls.allocation, cls.positions, cls.checked = study(cls.packets, cls.controls)
        cls.differences = comparison.compare_all(
            cls.packets, cls.allocation, comparison.read_prefixes(REPO / PREFIXES),
        )
        cls.stats = comparison.summarize(cls.differences)

    def test_full_tape_and_gains(self):
        self.assertEqual((len(self.allocation), len(self.positions), self.checked), (3600, 6111, 2630))
        total = self.stats["overall"]
        self.assertEqual((total["full"], total["cut"], total["stop"]), (919, 1307, 1374))
        self.assertEqual((total["gains"], total["added_rows"], total["added_shares"]), (248, 435, 120274))
        self.assertEqual(total["added_reserve_micro"], 4_134_473_920_185)
        self.assertEqual(self.stats["by_mode"]["II"]["added_shares"], 119511)

    def test_first_examples_and_one_packet_alone(self):
        _, info = comparison.examples(self.differences, self.packets, self.active, self.allocation)
        first = info["FIRST_TABLE"]
        self.assertEqual((first["case"]["model"], first["case"]["step"], first["case"]["mode"]), ("H", 6, "II"))
        self.assertEqual(first["added_by_issue"], {"T015": 1, "T016": 1, "T017": 240})
        self.assertEqual((first["prefix_plus_one"]["s10"], first["prefix_plus_one"]["issue"]), (-581091, "T014"))
        earliest = info["FIRST_STEP"]
        self.assertEqual((earliest["case"]["model"], earliest["case"]["step"]), ("B", 5))
        self.assertEqual(earliest["added_by_issue"], {"T018": 262})
        key = ("H", 6)
        decisions, _, _ = study({key: self.packets[key]}, {key: self.controls[key]})
        self.assertEqual(decisions, {(*key, mode): self.allocation[(*key, mode)] for mode in ("I", "II")})

    def test_phase_without_old_answers_and_unknown_if_comparison_requested(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (MANIFEST, PACKAGES, SIGNALS):
                (root / relative.parent).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / relative, root / relative)
            out = root / "output"
            self.assertEqual(run(root, out, freeze_only=True), 0)
            for name in ("allocation.csv", "buys.csv"):
                self.assertEqual((out / name).read_bytes(), (HERE / "output" / name).read_bytes())
            self.assertEqual(run(root, out), 2)
            result = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((result["status"], result["primary_status"]), ("UNKNOWN", "OK"))
            self.assertFalse((out / "comparison.csv").exists())

    def test_modular_repeat_keeps_contract_columns_and_empty_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(run(REPO, out), 0)
            content = io.StringIO((out / "allocation.csv").read_text(encoding="utf-8"))
            rows = csv.DictReader(content)
            self.assertEqual(rows.fieldnames, ["model", "step", "mode", "status", "keep", "released"])
            for row in rows:
                self.assertEqual(row["status"] == "STOP", row["keep"] == row["released"] == "")


if __name__ == "__main__":
    unittest.main()
