"""Авторские проверки выбора продаж, целых лотов и сверки сохраненных пакетов."""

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
from itertools import combinations, product
from pathlib import Path

import comparison
from allocate import allocate, baseline
from run import MANIFEST, PACKAGES, R107_ALLOC, R107_BUYS, SIGNALS, run
from study import margins, read_packets, sent_buys, study


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def row(old, mark, sent, limit):
    return dict(old=old, mark=mark, sent=sent, limit=limit)


def problem(opening, rows):
    stock = sum(r["old"] * r["mark"] * 10_000 for r in rows.values())
    return dict(nav=opening + stock, opening=opening, rows=rows)


def outcome_minima(book, buys, confirmed):
    """Независимый денежный расчет для малого вымышленного исхода."""
    options = []
    issues = sorted(book["rows"])
    rows = [book["rows"][key] for key in issues]
    for key, r in zip(issues, rows):
        if r["sent"] > 0:
            fills = range(buys.get(key, 0) + 1)
            prices = (1, r["limit"])
        elif r["sent"] < 0:
            fills = (r["sent"],) if key in confirmed else range(r["sent"], 1)
            prices = (r["limit"], r["limit"] + 2)
        else:
            fills = (0,)
            prices = ()
        options.append([(q, p) for q in fills for p in (prices if q else (0,))])
    lowest80, lowest10 = [], []
    for fills in product(*options):
        cash, claims, values = book["opening"], 0, {}
        for key, r, (quantity, fill_price) in zip(issues, rows, fills):
            gross = 10_000 * fill_price * abs(quantity)
            fee = 3 * fill_price * abs(quantity)
            cash -= gross + fee if quantity > 0 else 0
            claims += gross - fee if quantity < 0 else 0
            values[key] = (r["old"] + quantity) * r["mark"] * 10_000
        stock = sum(values.values())
        nav = cash + claims + stock
        lowest80.append(8 * nav - 10 * stock)
        lowest10.append(min((nav - 10 * value, key) for key, value in values.items()))
    single, issue = min(lowest10)
    return min(lowest80), single, issue


def exhaustive_solution(book, budget, fixed=False):
    """Перебор допустим только здесь, для нескольких малых тестовых пакетов."""
    asked = sent_buys(book)
    rows = book["rows"]
    sells = sorted(key for key, r in rows.items() if r["sent"] < 0)
    if fixed:
        by_value = sorted(sells, key=lambda key: (rows[key]["sent"] * rows[key]["mark"], key))
        subsets = [tuple(sorted(by_value[:budget]))]
    else:
        subsets = [keys for n in range(min(budget, len(sells)) + 1) for keys in combinations(sells, n)]
    considered = []
    for amounts in product(*(range(n + 1) for n in asked.values())):
        buys = {key: n for key, n in zip(asked, amounts) if n}
        for required in subsets:
            s80, s10, issue = outcome_minima(book, buys, required)
            if (s80, s10, issue) != margins(book, buys, required):
                raise AssertionError((book, buys, required, s80, s10, issue))
            if min(s80, s10) >= 0:
                considered.append((amounts, required, s80, buys))
    if not considered:
        return dict(status="STOP", required=None, keep=None, buys=None, released=None)
    amounts, required, _, buys = min(
        considered, key=lambda r: (tuple(-n for n in r[0]), len(r[1]), -r[2], r[1])
    )
    released = sum((asked[key] - n) * 10_003 * rows[key]["limit"] for key, n in zip(asked, amounts))
    return dict(status="CUT" if released else "FULL", required=required,
                keep=sum(amounts), buys=buys, released=released)


class AllocationTest(unittest.TestCase):
    def test_isolated_import_and_conventions(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "allocate.py"
            shutil.copyfile(HERE / path.name, path)
            script = """
import importlib.util
import sys
spec = importlib.util.spec_from_file_location('r108_allocate', sys.argv[1])
module = importlib.util.module_from_spec(spec)
before = tuple(sys.path)
spec.loader.exec_module(module)
assert tuple(sys.path) == before
book = {"nav": 100_000_000, "opening": 80_000_000, "rows": {
    "A": {"old": 2, "mark": 1000, "sent": -2, "limit": 999},
    "B": {"old": 0, "mark": 100, "sent": 3, "limit": 100},
}}
expected = {"status":"FULL","required":("A",),"keep":3,"buys":{"B":3},"released":0}
assert module.allocate(book,1) == expected
assert module.baseline(book,1) == expected
"""
            subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(path)],
                cwd=temp, check=True, capture_output=True, text=True,
            )
        for operation in (allocate, baseline):
            self.assertEqual(list(inspect.signature(operation).parameters), ["problem", "k"])

    def test_exhaustive_small_buy_vectors_and_sale_subsets(self):
        cases = [
            problem(5_000_000, {"A": row(0, 20, 4, 20), "B": row(0, 20, 2, 20)}),
            problem(2_210_000, {
                "A": row(2, 15, -1, 13), "B": row(1, 20, 2, 21),
                "C": row(1, 20, -1, 18), "D": row(0, 25, 2, 27),
            }),
            problem(1_000_000, {"A": row(2, 16, -2, 13), "B": row(0, 12, 3, 15)}),
            problem(17_500_000, {
                "A": row(1, 750, -1, 748), "B": row(1, 750, -1, 750), "C": row(1, 750, -1, 749),
            } | {str(i): row(1, 750, 0, None) for i in range(8)}),
            problem(80_000_000, {"A": row(1, 1000, 0, None), "B": row(1, 1000, -1, 1000)}),
        ]
        for p, k, fixed in product(cases, (0, 1, 2, 4), (False, True)):
            with self.subTest(p=p, k=k, fixed=fixed):
                operation = baseline if fixed else allocate
                self.assertEqual(operation(p, k), exhaustive_solution(p, k, fixed))

    def test_minimum_count_then_gain_then_key(self):
        base = {str(i): row(1, 750, 0, None) for i in range(9)}
        tie = problem(17_500_000, base | {"A": row(1, 750, -1, 750), "B": row(1, 750, -1, 750)})
        self.assertEqual(allocate(tie, 2)["required"], ("A",))
        self.assertEqual(baseline(tie, 2)["required"], ("A", "B"))
        strong_b = problem(17_500_000, base | {"A": row(1, 750, -1, 749), "B": row(1, 750, -1, 750)})
        self.assertEqual(allocate(strong_b, 2)["required"], ("B",))
        self.assertEqual(baseline(strong_b, 1)["required"], ("A",))

    def test_zero_and_touch_and_fixed_original_reserve(self):
        rows = {str(i): row(1, 1000, 0, None) for i in range(8)}
        at_limit = problem(20_000_000, rows)
        self.assertEqual(allocate(at_limit, 3), dict(status="FULL", required=(), keep=0, buys={}, released=0))
        at_limit["rows"]["new"] = row(0, 100, 1, 100)
        self.assertEqual(allocate(at_limit, 0), dict(status="CUT", required=(), keep=0, buys={}, released=1_000_300))
        single = problem(10_000_300, {"A": row(0, 100, 2, 100)})
        answer = allocate(single, 0)
        self.assertEqual(answer, dict(status="CUT", required=(), keep=1, buys={"A": 1}, released=1_000_300))
        self.assertEqual(margins(single, answer["buys"], answer["required"])[1], 0)
        credit = problem(1_000_299, {"A": row(1, 1000, -1, 1000), "B": row(0, 100, 1, 100)})
        for operation in (allocate, baseline):
            with self.assertRaisesRegex(ValueError, "^STOP: полный резерв"):
                operation(credit, 1)

    def test_continues_after_skipped_and_partial_rows(self):
        p = problem(100_000_000, {
            "D": row(0, 100, 5, 100), "B": row(0, 100, 15, 100),
            "A": row(0, 2000, 1, 2000), "C": row(0, 100, 1, 100),
        })
        old = deepcopy(p)
        actual = allocate(p, 0)
        self.assertEqual(actual["buys"], {"B": 9, "C": 1, "D": 5})
        self.assertEqual(actual["released"], 26_007_800)
        self.assertEqual(p, old)
        p["rows"] = dict(reversed(p["rows"].items()))
        self.assertEqual(allocate(p, 0), actual)

    def test_new_individual_obligation_can_end_the_aggregate_interval(self):
        static = {f"T{i:03}": row(1, 810, 0, None) for i in range(8)}
        p = problem(17_300_000, static | {
            "A": row(0, 50, 1, 249), "B": row(0, 100, 1, 100),
            "S_BIG": row(1, 800, -1, 800), "S_SMALL": row(10, 99, -1, 99),
        })
        result = allocate(p, 1)
        self.assertEqual(p["nav"], 100_000_000)
        self.assertEqual(result["buys"], {"B": 1})
        self.assertEqual(result["required"], ("S_BIG",))
        self.assertLess(outcome_minima(p, {"A": 1}, ("S_SMALL",))[0], 0)
        self.assertLess(outcome_minima(p, {"A": 1}, ("S_BIG",))[1], 0)
        self.assertEqual(result, exhaustive_solution(p, 1))

    def test_larger_budget_and_large_quantity(self):
        nav = 10**30
        proposed = nav // 10_003
        p = problem(nav, {"A": row(0, 1, proposed, 1)})
        keep = nav // 100_003
        self.assertEqual(allocate(p, 10**100), dict(
            status="CUT", required=(), keep=keep, buys={"A": keep}, released=(proposed - keep) * 10_003,
        ))

    def test_counterexample_to_total_quantity_and_reserve(self):
        data = comparison.counterexample()
        a, b = (data["outcomes"][k] for k in ("allocation", "baseline"))
        self.assertEqual((a["required"], a["keep"], a["s10"]), (("S_SMALL",), 1, 0))
        self.assertEqual((b["required"], b["keep"]), (("S_BIG",), 9))
        self.assertEqual((a["reserved_micro"], b["reserved_micro"]), (2_490_747, 9_002_700))
        self.assertEqual(allocate(data["problem"], 1), exhaustive_solution(data["problem"], 1))


    def test_invalid_keys_are_checked_before_rows(self):
        order = row(0, 500, 1, 500)
        p = problem(100_000_000, {"A": order})
        for solve in (allocate, baseline):
            with self.subTest(solver=solve.__name__, key=None):
                with self.assertRaisesRegex(ValueError, "^UNKNOWN: rows/key"):
                    solve(p | {"rows": {"A": None, " ": order, None: order}}, 0)
            for key in ("", " ", "\t\n", 7):
                with self.subTest(solver=solve.__name__, key=key):
                    with self.assertRaisesRegex(ValueError, "^STOP: ключи rows"):
                        solve(p | {"rows": {key: order}}, 0)
            with self.assertRaisesRegex(ValueError, "^STOP: ключи rows"):
                solve(p | {"rows": {"A": None, " ": order}}, 0)

    def test_nonblank_keys_are_preserved_exactly(self):
        order = row(0, 500, 1, 500)
        p = problem(100_000_000, {"A": order, " A ": order})
        for solve in (allocate, baseline):
            with self.subTest(solver=solve.__name__):
                self.assertEqual(solve(p, 0)["buys"], {" A ": 1, "A": 1})

    def test_unknown_and_stop_on_invalid_inputs(self):
        p = problem(100_000_000, {"A": row(0, 100, 5, 100)})
        for name in ("nav", "opening", "rows"):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                allocate(p | {name: None}, 1)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            baseline(p, None)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            allocate(p | {"rows": {"A": row(0, 100, 5, None)}}, 1)
        for k in (True, 1.0, -1):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                allocate(p, k)
        for r in (
            row(True, 100, 0, None), row(0, 100.0, 5, 100), row(0, 100, True, 100),
            row(0, 100, 1, 99), row(1, 100, -1, 101), row(1, 100, -2, 100),
            row(0, 100, 0, 100), row(0, 100, 1, True),
        ):
            with self.subTest(row=r), self.assertRaisesRegex(ValueError, "^STOP"):
                baseline(p | {"rows": {"A": r}}, 1)


class TapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packets, cls.controls, cls.active = read_packets(REPO / PACKAGES, REPO / SIGNALS)
        cls.joint, cls.fixed, cls.checked = study(cls.packets, cls.controls)
        cls.results = comparison.compare_all(cls.packets, cls.joint, cls.fixed)
        cls.stats = comparison.summarize(cls.results)

    def test_all_comparisons_and_r107_edges(self):
        reference = comparison.read_reference(REPO / R107_ALLOC, REPO / R107_BUYS)
        self.assertEqual(comparison.verify_edges(reference, self.joint, self.fixed), 7200)
        self.assertEqual((len(self.joint), len(self.fixed)), (7200, 7200))
        self.assertEqual(self.checked, {"allocation": 5288, "baseline": 4621})
        total = self.stats["overall"]
        self.assertEqual((total["rescued"], total["comparable"], total["different_vectors"]), (278, 4176, 0))
        self.assertEqual((total["different_required"], total["fewer_required"]), (1651, 1646))
        self.assertEqual((total["conditional_rescue_keep"], total["conditional_rescue_reserved"]),
                         (136729, 6_836_908_467_403))
        self.assertEqual((total["delta_keep"], total["delta_reserved"]), (0, 0))

    def test_rescues_and_independent_single_package(self):
        _, (one, two) = comparison.rescue_examples(self.results, self.packets, self.active, self.joint)
        self.assertEqual((one["case"]["step"], one["fixed"], one["required"]), (52, ("T101",), ("T104",)))
        self.assertEqual((two["case"]["step"], two["fixed"], two["required"]), (9, ("T013", "T016"), ("T013", "T018")))
        self.assertEqual(one["fixed_zero"]["s10"], -23741629)
        self.assertEqual(two["fixed_zero"]["s10"], -32564860)
        key = ("H", 9)
        joint, fixed, _ = study({key: self.packets[key]}, {key: self.controls[key]})
        for budget in ("0", "1", "2", "ALL"):
            self.assertEqual(joint[(*key, budget)], self.joint[(*key, budget)])
            self.assertEqual(fixed[(*key, budget)], self.fixed[(*key, budget)])

    def test_pre_reference_phase_reproduces_and_reports_missing_control(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in (MANIFEST, PACKAGES, SIGNALS):
                (root / relative.parent).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / relative, root / relative)
            out = root / "output"
            self.assertEqual(run(root, out, freeze_only=True), 0)
            for name in ("allocation.csv", "baseline.csv"):
                self.assertEqual((out / name).read_bytes(), (HERE / "output" / name).read_bytes())
            self.assertEqual(run(root, out), 2)
            result = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((result["status"], result["primary_status"]), ("UNKNOWN", "OK"))
            self.assertFalse((out / "comparison.csv").exists())

    def test_output_schema_and_no_zero_substitution(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            self.assertEqual(run(REPO, out), 0)
            for name in ("allocation.csv", "baseline.csv"):
                reader = csv.DictReader(io.StringIO((out / name).read_text(encoding="utf-8")))
                self.assertEqual(reader.fieldnames,
                                 ["model", "step", "budget", "status", "required", "keep", "released", "buys"])
                for current in reader:
                    fields = (current["required"], current["keep"], current["released"], current["buys"])
                    self.assertEqual(current["status"] == "STOP", fields == ("",) * 4)
            reader = csv.DictReader(io.StringIO((out / "comparison.csv").read_text(encoding="utf-8")))
            for case in reader:
                self.assertEqual(case["comparable"] == "0", case["delta_keep"] == case["delta_reserved"] == "")


if __name__ == "__main__":
    unittest.main()
