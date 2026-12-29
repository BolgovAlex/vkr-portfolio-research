"""Независимый перебор малых задач и проверки контрактных таблиц R107"""

from copy import deepcopy
import csv
import importlib.util
import inspect
from itertools import product
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r107_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
confirmations = run.module("confirmations").confirmations


def row(old, mark, sent=0, limit=None):
    return dict(old=old, mark=mark, sent=sent, limit=limit)


def problem(cash, **rows) -> dict:
    nav = cash + sum(r["old"] * r["mark"] * 10_000 for r in rows.values())
    return dict(nav=nav, opening=cash, rows=rows)


def direct(p, fill, prices=None):
    """По остаткам, кассе и чистой выручке, без коэффициентов алгоритма"""
    cash = p["opening"]
    claim = 0
    values = {}
    for key, r in p["rows"].items():
        n = fill.get(key, 0)
        if n:
            price = r["limit"] if prices is None else prices[key]
            if n > 0:
                cash -= n * price * 10_003
            else:
                claim -= n * price * 9_997
        values[key] = (r["old"] + n) * r["mark"] * 10_000
    nav = cash + claim + sum(values.values())
    b, issue = min((nav - 10 * v, k) for k, v in values.items())
    return 8 * nav - 10 * sum(values.values()), b, issue


def tiny_exhaustive(p):
    """Все подмножества строк и все отдельные целые количества на лимитах"""
    rows = p["rows"]
    keys = sorted(rows)
    sales = [k for k in keys if rows[k]["sent"] < 0]
    options = []
    last = None
    for flags in product((False, True), repeat=len(sales)):
        required = tuple(k for k, use in zip(sales, flags, strict=True) if use)
        quantities = []
        for k in keys:
            n = rows[k]["sent"]
            quantities.append([n] if k in required else range(min(n, 0), max(n, 0) + 1))
        results = [direct(p, dict(zip(keys, vector, strict=True))) for vector in product(*quantities)]
        a = min(v[0] for v in results)
        b, issue = min(v[1:] for v in results)
        last = dict(status="STOP", required=None, s80=a, s10=b, issue=issue)
        if min(a, b) >= 0:
            options.append(dict(status="CONDITIONAL" if required else "FREE",
                                required=required, s80=a, s10=b, issue=issue))
    return min(options, key=lambda x: (len(x["required"]), -x["s80"], x["required"])) if options else last


def equal_positions(price=900) -> dict[str, dict]:
    return {k: row(1, price) for k in "ABCDEFGHI"}


class Small(unittest.TestCase):
    def assert_exact(self, p):
        result = confirmations(p)
        self.assertEqual(result, tiny_exhaustive(p))
        return result

    def test_tied_gain_and_larger_gain(self):
        for limit, want in ((900, "A"), (899, "B")):
            rows = equal_positions()
            rows.update(A=row(1, 900, -1, limit), B=row(1, 900, -1, 900), J=row(0, 500, 1, 500))
            p = problem(19_000_000, **dict(reversed(list(rows.items()))))
            self.assertEqual(self.assert_exact(p)["required"], (want,))

    def test_zero_buys_and_zero_slacks(self):
        rows = equal_positions(1000)
        rows["I"] = row(1, 1000, -1, 1000)
        got = self.assert_exact(problem(10_003_000, **rows))
        self.assertEqual(got, dict(status="CONDITIONAL", required=("I",), s80=0, s10=0, issue="A"))
        rows.pop("I")
        self.assertEqual(self.assert_exact(problem(20_000_000, **rows))["required"], ())
        self.assertEqual(self.assert_exact(problem(90_000_000, Z=row(1, 1000, -1, 1000)))["s10"], 0)

    def test_no_sales(self):
        p = problem(100_000_000, A=row(0, 999, 1, 999))
        self.assertEqual(self.assert_exact(p)["required"], ())
        p = problem(100_000_000, A=row(0, 1000, 1, 1000))
        self.assertEqual(self.assert_exact(p)["status"], "STOP")
        got = self.assert_exact(problem(19_000_000, **equal_positions()))
        self.assertIsNone(got["required"])
        self.assertLess(got["s80"], 0)
        self.assertGreater(got["s10"], 0)

    def test_forced_by_fraction_and_unrelated_sale(self):
        p = problem(86_000_000, X=row(2, 550, -1, 549), Y=row(1, 300, -1, 300))
        self.assertEqual(self.assert_exact(p)["required"], ("X",))
        p = problem(89_000_000, X=row(1, 1000), Y=row(1, 100, -1, 100))
        self.assertEqual(self.assert_exact(p)["s10"], -300)
        self.assertEqual(confirmations(p)["status"], "STOP")

    def test_distinct_issues_and_partial_quantities(self):
        # Меняются старые позиции и цены, доходы от продажи в резерв не попадают
        for cash, buy, sale in product((16, 20, 40, 100), (0, 1, 2), (1, 2)):
            rows = equal_positions()
            rows.update(A=row(2, 450, -sale, 440), B=row(3, 300, -2, 300),
                        C=row(2, 450, -2, 449), J=row(0, 310, buy, 312 if buy else None))
            self.assert_exact(problem(cash * 1_000_000, **rows))

    def test_adverse_prices(self):
        p = problem(900_000, A=row(2, 3, -2, 2), B=row(0, 1, 2, 3))
        for a, b in product(range(-2, 1), range(3)):
            f = dict(A=a, B=b)
            worst = direct(p, f)
            for x, y in product((2, 3, 4, 10**20), (1, 2, 3)):
                other = direct(p, f, dict(A=x, B=y))
                self.assertGreaterEqual(other[0], worst[0])
                self.assertGreaterEqual(other[1], worst[1])


class Contract(unittest.TestCase):
    def setUp(self):
        self.p = problem(400_000, X=row(1, 2, -1, 1), Y=row(0, 2, 1, 3), Z=row(2, 2))

    def test_api_and_permutation(self):
        self.assertEqual(str(inspect.signature(confirmations)), "(problem)")
        old = deepcopy(self.p)
        a = confirmations(self.p)
        self.assertEqual(old, self.p)
        self.assertEqual(a, confirmations(dict(self.p, rows=dict(reversed(list(self.p["rows"].items()))))))
        self.assertEqual(set(a), {"status", "required", "s80", "s10", "issue"})
        self.assertIs(type(a["issue"]), str)
        self.assertIs(type(a["s80"]), int)
        self.assertIs(type(a["s10"]), int)
        self.assertEqual(a["status"], "FREE")
        self.assertIs(type(a["required"]), tuple)
        stop = confirmations(problem(200_000, **self.p["rows"]))
        self.assertEqual(stop["status"], "STOP")
        self.assertIsNone(stop["required"])

    def test_missing(self):
        for name in ("rows", "opening", "nav", "old", "sent", "mark", "limit"):
            p = deepcopy(self.p)
            d = p if name in p else p["rows"]["Y"]
            d.pop(name)
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                confirmations(p)
            d[name] = None
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                confirmations(p)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            confirmations(None)

    def test_bad_types_balance_reserve(self):
        for name in ("opening", "nav", "old", "sent", "mark", "limit"):
            for bad in (False, True, 1.0, "0"):
                p = deepcopy(self.p)
                d = p if name in p else p["rows"]["X"]
                d[name] = bad
                with self.assertRaisesRegex(ValueError, "^STOP"):
                    confirmations(p)
        for p in (problem(1), problem(0, A=row(0, 1)), problem(-1, A=row(1, 1)),
                  problem(1, A=row(1, 2, -2, 2)), problem(1, A=row(1, 1, -1, 2)),
                  problem(1, A=row(1, 1, -1, 0)), problem(1, A=row(1, 0)),
                  problem(100000, A=row(-1, 1)), problem(100000, A=row(0, 3, 1, 2)),
                  problem(1, A=row(0, 1, 0, 1)), problem(10002, A=row(0, 1, 1, 1)),
                  problem(0, A=row(10, 5, -10, 5), B=row(0, 1, 1, 1)),
                  problem(1, A=dict(row(1, 1), active=0)), dict(self.p, reserve=0),
                  dict(self.p, nav=1), dict(self.p, rows={1: row(1, 1)})):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                confirmations(p)
        self.assertEqual(confirmations(problem(10003, A=row(0, 1, 1, 1)))["status"], "STOP")


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        digest = run.verify_primary(ROOT)
        cls.answers, cls.proofs, cls.sales = run.calculate(ROOT)
        cls.controlled = run.compare(ROOT, digest, cls.proofs)

    def test_all_certificates(self):
        self.assertEqual(len(self.proofs), 1800)
        self.assertEqual(self.controlled, 3600)
        for (_, p, _), proof in zip(run.packages(ROOT), self.proofs, strict=True):
            self.assertEqual(direct(p, proof["fill80"])[0], proof["s80"])
            self.assertEqual(direct(p, proof["fill10"])[1:], (proof["s10"], proof["issue"]))
            if proof["required"] is None:
                self.assertLess(min(proof["II10"], proof["II80"]), 0)
                self.assertEqual(proof["status"], "STOP")
                continue
            self.assertGreaterEqual(min(proof["s80"], proof["s10"]), 0)
            self.assertLessEqual(proof["s80"], proof["II80"])
            self.assertLessEqual(proof["s10"], proof["II10"])
            self.assertTrue(set(proof["forced10"]) <= set(proof["required"]))
            if proof["additional"]:
                self.assertLess(proof["best_one_less80"], 0)
            else:
                self.assertEqual(tuple(proof["forced10"]), proof["required"])

    def test_replacements_at_fixed_size(self):
        details = {(s["model"], s["step"], s["key"]): s for s in self.sales}
        self.assertEqual(len(details), 7128)
        seen = 0
        for (_, p, _), proof in zip(run.packages(ROOT), self.proofs, strict=True):
            if not proof["required"]:
                continue
            required = set(proof["required"])
            all_sales = {k for k, v in p["rows"].items() if v["sent"] < 0}
            for key in required:
                line = details[proof["model"], proof["step"], key]
                self.assertLess(min(line["drop80"], line["drop10"]), 0)
                for other in all_sales - required:
                    swapped = (required - {key}) | {other}
                    fill = {k: v["sent"] for k, v in p["rows"].items() if k in swapped or v["sent"] > 0}
                    new_total = direct(p, fill)[0]
                    full_except = {k: v["sent"] for k, v in p["rows"].items() if k != key}
                    new_single = direct(p, full_except)[1]
                    possible = min(new_total, new_single) >= 0
                    self.assertEqual(possible, other in (line["substitutes"] or []))
                    if possible:
                        self.assertLessEqual(new_total, proof["s80"])
                        seen += 1
        self.assertEqual(seen, 1318)

    def test_isolated_current_input(self):
        with (ROOT / run.INPUT / "packages.csv").open(encoding="utf-8") as file:
            package = next(csv.DictReader(file))
        with (ROOT / run.INPUT / "signals.csv").open(encoding="utf-8") as file:
            source = csv.DictReader(file)
            signals = [next(source) for _ in range(8)]
        p, _ = run.current(package, signals)
        changed = dict(package, reserve="0", old80="0", old10="0")
        self.assertEqual(p, run.current(changed, signals)[0])
        with patch("builtins.open", side_effect=AssertionError("unexpected input")):
            result = confirmations(p)
        self.assertEqual(result["s10"], self.answers[0]["s10"])
        self.assertEqual(result["issue"], "T004")

    def test_reference_is_not_a_decision_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                run.verify_primary(root)
            (root / run.REVIEW).mkdir(parents=True)
            (root / run.REVIEW / "astra.sha256").write_text("wrong", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^STOP"):
                run.verify_primary(root)
        original = Path.open
        def isolated(path, *args, **kwargs):
            if path == ROOT / run.CONTROL:
                raise AssertionError("early control")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", isolated):
            run.verify_primary(ROOT)
            answers = [item[0] for item in run.primary(ROOT)]
        self.assertEqual(answers, self.answers)

    def test_counts_and_status_serialization(self):
        groups, _ = run.summarize(self.proofs, self.sales)
        self.assertEqual([(g["strict"], g["one"], g["stop"], g["saved"]) for g in groups],
                         [(65, 0, 448, 81), (127, 0, 436, 183), (599, 299, 0, 633)])
        with tempfile.TemporaryDirectory() as temp:
            run.write_csv(Path(temp), "confirmations", self.answers)
            with (Path(temp) / "confirmations.csv").open(encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
        self.assertEqual(list(rows[0]), ["model", "step", "status", "required_count", "s80", "s10", "issue"])
        for r in rows:
            self.assertEqual(r["required_count"] == "", r["status"] == "STOP")
            self.assertEqual(r["required_count"] == "0", r["status"] == "FREE")
