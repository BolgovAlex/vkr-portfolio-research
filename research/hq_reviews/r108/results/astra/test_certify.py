"""Проверки R108. Прямой счет при каждом целом исполнении только на малых примерах"""

import csv
from copy import deepcopy
import importlib.util
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r108_astra", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
certify = run.module("certify").certify
STOP = dict(status="STOP", required=None, s80=None, s10=None, issue=None)


def row(old, mark, sent=0, limit=None):
    return dict(old=old, mark=mark, sent=sent, limit=limit)


def problem(cash, **rows) -> dict:
    stock = sum(r["old"] * r["mark"] * 10_000 for r in rows.values())
    return dict(rows=rows, nav=cash + stock, opening=cash)


def account(p, fills, better=False):
    """Отдельно учесть закрытые покупки, права на выручку и остаток каждой позиции"""
    cash = p["opening"]
    receivable = 0
    stock = {}
    for key, r in p["rows"].items():
        q = fills.get(key, 0)
        if not min(0, r["sent"]) <= q <= max(0, r["sent"]):
            raise AssertionError("quantity")
        if q:
            price = r["limit"]
            if better:
                price = max(1, price - 1) if q > 0 else price + 1
            cents = price * abs(q)
            if q > 0:
                cash -= 10_000 * cents + 3 * cents
            else:
                receivable += 10_000 * cents - 3 * cents
        stock[key] = (r["old"] + q) * r["mark"] * 10_000
    nav = cash + receivable + sum(stock.values())
    return 8 * nav - 10 * sum(stock.values()), min((nav - 10 * v, i) for i, v in stock.items())


def worst(p, required):
    rows = p["rows"]
    quantities = []
    for key, r in rows.items():
        q = r["sent"]
        quantities.append((q,) if key in required else range(min(0, q), max(0, q) + 1))
    outcomes = [account(p, dict(zip(rows, q))) for q in product(*quantities)]
    return min(a for a, _ in outcomes), min(b for _, b in outcomes)


def exhaustive(p, k):
    sales = sorted(i for i, r in p["rows"].items() if r["sent"] < 0)
    candidates = {}
    for flags in product((False, True), repeat=len(sales)):
        keys = tuple(i for i, flag in zip(sales, flags) if flag)
        if len(keys) <= k:
            a, (b, issue) = worst(p, keys)
            if a >= 0 and b >= 0:
                candidates[len(keys), -a, keys] = dict(
                    status="CONDITIONAL" if keys else "FREE", required=keys, s80=a, s10=b, issue=issue)
    return candidates[min(candidates)] if candidates else STOP


class ExactTests(unittest.TestCase):
    def test_partial_and_all_subsets(self):
        for cash, sell, buy in product((16, 20, 40, 100), (-1, -2), (0, 1, 2)):
            p = problem(cash * 1_000_000, A=row(2, 450, sell, 440), B=row(3, 300, -2, 300),
                        C=row(2, 450, -2, 449), J=row(0, 310, buy, 312 if buy else None),
                        **{i: row(1, 900) for i in "DEFGHI"})
            copy = deepcopy(p)
            for k in range(5):
                with self.subTest(cash=cash, sell=sell, buy=buy, k=k):
                    self.assertEqual(certify(p, k), exhaustive(p, k))
            self.assertEqual(p, copy)

    def test_zero_on_both_limits(self):
        held = {i: row(1, 1000) for i in "HGFEDCBA"}
        p = problem(10_003_000, I=row(1, 1000, -1, 1000), **held)
        self.assertEqual(certify(p, 0), STOP)
        self.assertEqual(certify(p, 1), dict(status="CONDITIONAL", required=("I",),
                                            s80=0, s10=0, issue="A"))
        no_sales = problem(20_000_000, **held)
        self.assertEqual(certify(no_sales, 5), dict(status="FREE", required=(),
                                                   s80=0, s10=0, issue="A"))
        self.assertEqual(certify(problem(9_999_999, **held), 9), STOP)

    def test_same_size_gain_and_key_order(self):
        fixed = {i: row(1, 900) for i in "IHGFEDC"}
        for limit, winner in [(900, "A"), (899, "B")]:
            p = problem(19_000_000, B=row(1, 900, -1, 900), A=row(1, 900, -1, limit),
                        X=row(0, 500, 1, 500), **fixed)
            for k in (1, 2, 10**30):
                self.assertEqual(certify(p, k), exhaustive(p, k))
                self.assertEqual(certify(p, k)["required"], (winner,))

    def test_small_forced_sale_outranks_two_larger(self):
        p = problem(73_000_000, A=row(1, 800, -1, 800), B=row(1, 700, -1, 700),
                    Z=row(2, 600, -1, 600), X=row(0, 500, 1, 500))
        for keys in (("A",), ("A", "B")):
            k = len(keys)
            self.assertEqual(worst(p, keys)[1], (-20_006_000, "Z"))
            self.assertEqual(certify(p, k), exhaustive(p, k))
            self.assertEqual(certify(p, k)["required"], ("Z",))
        self.assertEqual(certify(p, 0), STOP)

    def test_lower_notional_better_slack(self):
        p = problem(19_010_000, A=row(1, 900, -1, 850), B=row(1, 899, -1, 899),
                    X=row(0, 781, 1, 781), **{i: row(1, 900) for i in "CDEFGHI"})
        self.assertEqual(worst(p, ("A",))[0], -2_039_144)
        self.assertEqual(worst(p, ("B",))[0], 1_859_680)
        self.assertEqual(certify(p, 1), exhaustive(p, 1))
        self.assertEqual(certify(p, 1)["required"], ("B",))
        for a, b, x in product((-1, 0), (-1, 0), (0, 1)):
            fill = dict(A=a, B=b, X=x)
            low, (individual, _) = account(p, fill)
            high, (other, _) = account(p, fill, better=True)
            self.assertGreaterEqual(high, low)
            self.assertGreaterEqual(other, individual)

    def test_full_execution_is_fatal(self):
        # Одна покупка ровно на 10% до учета комиссии
        p = problem(100_000_000, Z=row(0, 1000, 1, 1000))
        self.assertEqual(certify(p, 4), STOP)
        # Полное исполнение нарушает только общую норму
        many = problem(19_000_000, **{i: row(1, 900) for i in "ABCDEFGHI"})
        self.assertGreater(worst(many, ())[1][0], 0)
        self.assertEqual(certify(many, 0), STOP)
        self.assertEqual(certify(problem(1, A=row(0, 1)), 0)["required"], ())

    def test_reject_unknown_and_malformed(self):
        p = problem(100_000_000, Q=row(2, 100, -1, 90), X=row(0, 800, 1, 801))
        for k in (False, 1.0, -1, "2"):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                certify(p, k)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            certify(p, None)
        for key in p:
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                certify({i: v for i, v in p.items() if i != key}, 2)
        for key in p["rows"]["Q"]:
            for absent in (False, True):
                bad = deepcopy(p)
                if absent:
                    del bad["rows"]["Q"][key]
                else:
                    bad["rows"]["Q"][key] = None
                with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                    certify(bad, 1)
        for replacement in (dict(mark=False), dict(mark=100.0), dict(sent=-3), dict(old=-1),
                            dict(limit=101), dict(sent=0), dict(active=1)):
            bad = deepcopy(p)
            bad["rows"]["Q"].update(replacement)
            with self.assertRaisesRegex(ValueError, "^STOP"):
                certify(bad, 1)
        for bad in (dict(p, rows={}), dict(p, nav=p["nav"] + 1), dict(p, opening=True),
                    problem(10_000, X=row(0, 1, 1, 1), Y=row(1, 1, -1, 1)),
                    problem(10_000_000, X=row(0, 25, 1, 24))):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                certify(bad, 1)


class ApplicationTests(unittest.TestCase):
    def test_isolated_input(self):
        packet = dict(model="T", step="7", nav="100000000", opening="88000000")
        item = dict(model="T", step="7", key="Y", old="1", mark="1200", sent="-1",
                    limit="1200", active="0")
        p, outside = run.current(packet, [item])
        self.assertEqual(outside, {"Y"})
        self.assertEqual(certify(p, 1)["required"], ("Y",))
        self.assertEqual(certify(p, 0), STOP)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            run.current(packet, [item, dict(item, step="8")])

    def test_complete_table_and_delayed_reference(self):
        original = Path.open

        def guarded(path, *args, **kwargs):
            self.assertNotEqual(path, ROOT / run.CONTROL)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", guarded):
            digest = run.verify_primary(ROOT)
            answers, causes, diagnostics, details = run.calculate(ROOT)
            groups, largest, frontier = run.summarize(answers, causes, diagnostics)
        third = next(s for s in frontier if s["model"] == "TOTAL" and s["k"] == 3)
        self.assertEqual((third["added"], third["from_limit10_at_2"], third["from_limit80_at_2"]),
                         (309, 11, 298))
        self.assertEqual(len(answers), 7200)
        self.assertEqual(run.compare(ROOT, digest, answers),
                         dict(matched_solutions=916, matched_stop_status=884))
        self.assertEqual([(i["admitted"], i["limit10"], i["limit80"], i["impossible"])
                          for i in groups if i["model"] == "TOTAL"],
                         [(3, 232, 681, 884), (302, 140, 474, 884),
                          (512, 95, 309, 884), (916, 0, 0, 884)])
        self.assertEqual([(r["lost"], r["extra_rows"], r["extra_value_micro"])
                          for r in largest if r["model"] == "TOTAL"],
                         [(0, 2, 17_611_360_000), (0, 301, 5_069_593_850_000)])
        with TemporaryDirectory() as tmp:
            run.write_csv(Path(tmp), "confirmations", answers)
            with (Path(tmp) / "confirmations.csv").open(encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames,
                                 "model step budget status required s80 s10 issue".split())
                for record, original_row in zip(reader, answers, strict=True):
                    values = [record[k] for k in ("required", "s80", "s10", "issue")]
                    if original_row["status"] == "STOP":
                        self.assertEqual(values, [""] * 4)
                    else:
                        self.assertEqual(tuple(json.loads(values[0])), original_row["required"])
                        self.assertTrue(all(values))
        self.assertEqual(len(details), 606)
        inputs = {(s["model"], int(s["step"])): p for s, p, _ in run.packages(ROOT)}
        for w in details:
            p = inputs[w["model"], w["step"]]
            for field in ("fill80", "fill10"):
                for key in w["confirmed"]:
                    self.assertEqual(w[field][key], p["rows"][key]["sent"])
            self.assertEqual(account(p, w["fill80"])[0], w["s80"])
            self.assertEqual(account(p, w["fill10"])[1], (w["s10"], w["issue"]))


if __name__ == "__main__":
    unittest.main()
