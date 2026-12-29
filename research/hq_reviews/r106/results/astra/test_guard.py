"""Проверки контракта, достижимости и результата на независимых строках NEXT"""

import csv
from copy import deepcopy
import importlib.util
import inspect
from itertools import product
from pathlib import Path
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r106_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
guard = run.module("guard").guard


def row(old, mark, sent=0, limit=None):
    return dict(old=old, mark=mark, sent=sent, limit=limit)


def case(opening, **rows) -> dict:
    stock = sum(v["old"] * v["mark"] * 10_000 for v in rows.values())
    return dict(nav=opening + stock, opening=opening, rows=rows)


def direct(problem, fill, prices=None):
    # Проверка по стоимости остатков, дебиторской задолженности и кассе
    nav = problem["opening"]
    values = {}
    for k, item in problem["rows"].items():
        n = fill.get(k, 0)
        if n:
            price = item["limit"] if prices is None else prices[k]
            nav -= n * price * (10003 if n > 0 else 9997)
        values[k] = (item["old"] + n) * item["mark"] * 10_000
    nav += sum(values.values())
    return 8 * nav - 10 * sum(values.values()), {k: nav - 10 * v for k, v in values.items()}


def outcomes(problem, mode):
    """Все количества. Все цены покупок, лимит и улучшения до отметки плюс цент для продаж"""
    def choices(item):
        n = item["sent"]
        if n == 0:
            return [(0, None)]
        pairs: list[tuple[int, int | None]] = [] if n < 0 and mode == "II" else [(0, None)]
        if n > 0:
            pairs.extend(product(range(1, n + 1), range(1, item["limit"] + 1)))
        else:
            quantities = [n] if mode == "II" else range(n, 0)
            pairs.extend(product(quantities, range(item["limit"], item["mark"] + 2)))
        return pairs

    names = list(problem["rows"])
    for values in product(*(choices(problem["rows"][k]) for k in names)):
        fill = {k: n for k, (n, _) in zip(names, values) if n}
        prices = {k: p for k, (n, p) in zip(names, values) if n}
        total, separate = direct(problem, fill, prices)
        yield total, separate, fill


class Exact(unittest.TestCase):
    def test_brute_force(self):
        packages = [
            case(400_000, A=row(1, 2, 2, 3), B=row(3, 3, -2, 1),
                 C=row(2, 3, -2, 3), D=row(3, 1)),
            case(200_000, X=row(1, 1, 1, 2), Y=row(1, 1, 2, 2), Z=row(2, 2, -2, 1)),
            case(0, C=row(2, 2, -1, 1), D=row(3, 1, -3, 1)),
            case(600_000, A=row(2, 1), B=row(2, 1)),
            case(40_012, P=row(0, 1, 2, 2)),
            case(55_000, Y=row(1, 1, -1, 1), X=row(0, 1, 1, 1)),
        ]
        for problem, mode in product(packages, ("I", "II")):
            with self.subTest(problem=problem, mode=mode):
                all_rows = list(outcomes(problem, mode))
                total = min(a for a, _, _ in all_rows)
                worst, key = min((v, k) for _, b, _ in all_rows for k, v in b.items())
                actual = guard(problem, mode)
                self.assertEqual((actual["s80"], actual["s10"], actual["issue"]),
                                 (total, worst, key))
                self.assertEqual([f for a, _, f in all_rows if a == total], [actual["fill80"]])
                self.assertEqual([f for _, b, f in all_rows if b[key] == worst], [actual["fill10"]])
                common = any(a == total and min(b.values()) == worst for a, b, _ in all_rows)
                self.assertEqual(common, min(direct(problem, actual["fill80"])[1].values()) == worst)

    def test_tied_issues_different_witnesses_but_common(self):
        # Продажа Z уменьшает запас A до нуля, при отказе ровно ноль у Z
        problem = case(8_000_030_000, Z=row(1, 100000, -1, 100000), A=row(1, 99997))
        actual = guard(problem, "I")
        self.assertEqual((actual["issue"], actual["s10"]), ("A", 0))
        self.assertEqual(actual["fill80"], {})
        self.assertEqual(actual["fill10"], {"Z": -1})
        self.assertEqual(min(direct(problem, {})[1].values()), 0)
        self.assertEqual(run.conditional(problem, set(), {"Z"})[2], ["A", "Z"])

    def test_equality_and_no_orders(self):
        problem = case(20_000, **{str(i): row(1, 1) for i in reversed(range(8))})
        expected = dict(s80=0, s10=0, issue="0", fill80={}, fill10={})
        for mode in ("I", "II"):
            self.assertEqual(guard(problem, mode), expected)

    def test_old_excess_and_large_sale_improvement(self):
        problem = case(0, X=row(1, 5, -1, 1))
        self.assertLess(guard(problem, "I")["s80"], 0)
        conditional = guard(problem, "II")
        self.assertEqual(conditional, dict(s80=8 * 9997, s10=9997, issue="X",
                                           fill80={"X": -1}, fill10={"X": -1}))
        a, b = direct(problem, {"X": -1}, {"X": 10**20})
        self.assertGreater(a, conditional["s80"])
        self.assertGreater(b["X"], conditional["s10"])

    def test_buy_reserve_exact_and_large_integer(self):
        n = 10**20
        problem = case(n * 10_003, P=row(0, 1, n, 1))
        answer = guard(problem, "II")
        self.assertEqual(answer["s10"], -9 * n * 10_000)
        self.assertEqual(answer["s80"], -2 * n * 10_000)
        self.assertEqual(answer["fill80"], {"P": n})


class Contract(unittest.TestCase):
    def setUp(self):
        self.p = case(200_000, X=row(1, 2, -1, 1), Y=row(0, 2, 1, 3), Z=row(2, 2))

    def test_shape_immutable_and_order(self):
        self.assertEqual(str(inspect.signature(guard)), "(problem, mode)")
        before = deepcopy(self.p)
        for mode in ("I", "II"):
            answer = guard(self.p, mode)
            self.assertEqual(set(answer), {"s80", "s10", "issue", "fill10", "fill80"})
            self.assertIs(type(answer["s80"]), int)
            self.assertIs(type(answer["s10"]), int)
            for fill in (answer["fill10"], answer["fill80"]):
                self.assertTrue(all(type(v) is int and v != 0 for v in fill.values()))
            rev = dict(self.p, rows=dict(reversed(list(self.p["rows"].items()))))
            self.assertEqual(guard(rev, mode), answer)
        self.assertEqual(self.p, before)

    def test_missing_and_unknown(self):
        for key in ("nav", "opening", "rows", "mark", "old", "limit", "sent"):
            problem = deepcopy(self.p)
            d = problem if key in problem else problem["rows"]["Y"]
            d.pop(key)
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                guard(problem, "I")
            d[key] = None
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                guard(problem, "I")
        for p, m in ((None, "I"), (self.p, None), (case(1, Z=row(0, 1)), None)):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                guard(p, m)

    def test_malformed(self):
        for name in ("nav", "opening", "mark", "old", "limit", "sent"):
            for bad in (False, True, 1.0, "1"):
                problem = deepcopy(self.p)
                d = problem if name in problem else problem["rows"]["Y"]
                d[name] = bad
                with self.assertRaisesRegex(ValueError, "^STOP"):
                    guard(problem, "I")
        for p in (case(1), case(0, A=row(0, 1)), case(-1, A=row(1, 1)),
                  case(1, A=row(1, 1, -2, 1)), case(1, A=row(1, 1, -1, 2)),
                  case(1, A=row(1, 1, -1, 0)), case(1, A=row(1, 0)),
                  case(100000, A=row(-1, 1)), case(100000, A=row(0, 3, 1, 2)),
                  case(1, A=row(0, 1, 0, 1)), case(10002, A=row(0, 1, 1, 1)),
                  case(0, A=row(10, 5, -10, 5), B=row(0, 1, 1, 1)),
                  case(1, A=dict(row(1, 1), active=1)), dict(self.p, reserve=1),
                  dict(self.p, nav=1), dict(self.p, rows={1: row(1, 1)})):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                guard(p, "II")
        for mode in ("", "III", 1, True):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                guard(self.p, mode)


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.verify_inputs(ROOT)
        cls.cases, cls.exits, cls.frontiers, cls.points = run.study(ROOT)

    def test_single_slice_and_controls(self):
        directory = ROOT / run.REVIEW / "shared"
        with (directory / "packages.csv").open(encoding="utf-8") as file:
            package = next(csv.DictReader(file))
        with (directory / "signals.csv").open(encoding="utf-8") as file:
            source = csv.DictReader(file)
            signals = [next(source) for _ in range(8)]
        problem, inactive = run.read_current(package, signals)
        pair, _ = run.inspect_package(guard, package, problem, inactive)
        self.assertEqual(pair, self.cases[:2])
        for key in ("old80", "old10", "reserve"):
            changed = dict(package, **{key: "0"})
            self.assertEqual(problem, run.read_current(changed, signals)[0])
            with self.assertRaisesRegex(ValueError, "^STOP pre-trade"):
                run.inspect_package(guard, changed, problem, inactive)

    def test_all_witnesses_direct(self):
        index = {(r["model"], r["step"], r["mode"]): r for r in self.cases}
        self.assertEqual(len(index), 3600)
        for line, problem, inactive in run.packages(ROOT):
            results = []
            for mode in ("I", "II"):
                r = index[line["model"], int(line["step"]), mode]
                a, b = direct(problem, r["fill80"])
                c, d = direct(problem, r["fill10"])
                self.assertEqual((a, min(d.values()), d[r["issue"]]), (r["s80"], r["s10"], r["s10"]))
                self.assertEqual((min(b.values()), c), (r["s10_at80"], r["s80_at10"]))
                self.assertEqual(r["common"], int(min(b.values()) == r["s10"]))
                self.assertEqual(r["issue_out"], int(r["issue"] in inactive))
                results.append(r)
            for key in ("s80", "s10"):
                self.assertLessEqual(results[0][key], results[1][key])
                self.assertLessEqual(results[0][key], results[0]["old" + key[1:]])

    def test_counts(self):
        result, margins = run.summarize(self.cases, self.exits)
        self.assertEqual([(r["pass80"], r["pass10"], r["both"], r["common"])
                          for r in result["groups"]],
                         [(1, 47, 0, 1), (598, 152, 152, 600), (1, 37, 0, 1),
                          (599, 164, 164, 600), (3, 600, 3, 3), (600, 600, 600, 600)])
        total = result["totals"]["I"]
        self.assertEqual((total["failed_from_bad"], total["failed_from_good"]), (1035, 762))
        self.assertEqual((total["missed10_at80"], total["missed80_at10"]), (121, 1532))
        self.assertEqual(len(margins), 21)
        self.assertEqual(min(abs(x[x["boundary"]]) for x in margins), 37596)
        self.assertEqual(result["exit_totals"]["forced_pass"], 750)

    def test_exit_frontier_both_sides(self):
        x, = self.frontiers
        self.assertEqual((x["model"], x["step"], x["pairs"], x["safe_pairs"]),
                         ("B", 580, 240578, 222825))
        _, problem, inactive = next(z for z in run.packages(ROOT)
                                    if (z[0]["model"], z[0]["step"]) == ("B", "580"))
        self.assertEqual(inactive, {"T558", "T559"})
        base = {k: v["sent"] for k, v in problem["rows"].items() if k not in inactive}
        self.assertEqual(len(self.points), 494)
        for point in self.points:
            n = point["max_second"]
            for qty in {0, n, min(n + 1, 486), 486}:
                a, b = direct(problem, dict(base, T558=-point["qty_first"], T559=-qty))
                self.assertGreater(a, 0)
                self.assertEqual(min(b.values()), b["T560"])
                self.assertEqual(min(b.values()) >= 0, qty <= n)
                if qty == n:
                    self.assertEqual(b["T560"], point["s10_last"])
                if qty == n + 1:
                    self.assertEqual(b["T560"], point["s10_next"])

    def test_version_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "^UNKNOWN input"):
                run.verify_inputs(root)
            (root / run.REVIEW).mkdir(parents=True)
            (root / run.REVIEW / "astra.sha256").write_text("wrong", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^STOP sha256"):
                run.verify_inputs(root)
