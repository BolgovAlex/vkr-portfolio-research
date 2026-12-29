"""Авторские проверки R105 без поиска, исходов и общих счетов"""

from copy import deepcopy
from fractions import Fraction as F
import importlib.util
import inspect
from math import comb
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r105_runner", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
kelly = runner.load(HERE / "kelly.py")
panels = runner.load(HERE / "panels.py")
cert = runner.load(HERE / "certificate.py")
KEYS = tuple(f"T{i:03}" for i in range(8))
PRICES = dict.fromkeys(KEYS, 10_000)
NAV = 100_000 * 1_000_000


class Contract(unittest.TestCase):
    def assert_rejected(self, message, nav: object = NAV, old=None, marks=None, keys=KEYS):
        for fn in (kelly.weights, kelly.target):
            with self.assertRaisesRegex(ValueError, "^" + message):
                fn(nav, {} if old is None else old, PRICES if marks is None else marks, keys)

    def test_api_and_no_mutation(self):
        old = {"T009": 12, "T004": 41}
        marks = {**PRICES, "T009": 50, "T010": None}
        before = deepcopy((old, marks))
        for fn, kind in ((kelly.weights, F), (kelly.target, int)):
            self.assertEqual(str(inspect.signature(fn)), "(nav, old, marks, selected)")
            got = fn(NAV, old, marks, KEYS)
            self.assertIs(type(got), dict)
            self.assertEqual(tuple(got), KEYS)
            self.assertTrue(all(type(v) is kind and v >= 0 for v in got.values()))
            self.assertEqual(got, fn(NAV, dict(reversed(list(old.items()))),
                                     dict(reversed(list(marks.items()))), KEYS[::-1]))
            self.assertEqual(before, (old, marks))

    def test_unknown(self):
        base = [NAV, {}, PRICES, KEYS]
        for fn in (kelly.weights, kelly.target):
            for i, name in enumerate(("nav", "old", "marks", "selected")):
                args = base.copy()
                args[i] = None
                with self.assertRaisesRegex(ValueError, "^UNKNOWN " + name):
                    fn(*args)
        self.assert_rejected("UNKNOWN marks/T004", marks={**PRICES, "T004": None})
        self.assert_rejected("UNKNOWN marks/T000", marks={})
        self.assert_rejected("UNKNOWN marks/T599", old={"T599": 1})
        self.assert_rejected("UNKNOWN old/T000", old={"T000": None})
        self.assert_rejected("UNKNOWN selected", keys=(*KEYS[:-1], None))

    def test_bad_values_and_bounds(self):
        for bad in (False, True, 0, -1, 1.0, "1", F(1)):
            self.assert_rejected("STOP nav", nav=bad)
            self.assert_rejected("STOP old/T000", old={"T000": bad})
            self.assert_rejected("STOP marks/T000", marks={**PRICES, "T000": bad})
        self.assert_rejected("STOP old exceeds", old={"T000": 1001})
        self.assert_rejected("STOP old exceeds", old={"T599": 1000, "T000": 1},
                             marks={**PRICES, "T599": 10_000})
        self.assert_rejected("STOP old", old=[])
        self.assert_rejected("STOP marks", marks=())
        for wrong in (KEYS[:7], KEYS + ("T599",), list(KEYS), KEYS[:7] + ("T000",),
                      KEYS[:7] + ("",), KEYS[:7] + (3,)):
            self.assert_rejected("STOP selected", keys=wrong)

    def test_exact_lot_threshold_and_zero(self):
        self.assertEqual(kelly.weights(NAV, {}, PRICES, KEYS), dict.fromkeys(KEYS, F(1250, 12503)))
        for delta, quantity in ((-1, 99), (0, 100), (1, 100)):
            self.assertEqual(kelly.target(100_024_000_000 + delta, {}, PRICES, KEYS),
                             dict.fromkeys(KEYS, quantity))
        self.assertEqual(kelly.target(1, {}, PRICES, KEYS), dict.fromkeys(KEYS, 0))


class Boundary(unittest.TestCase):
    def test_nine_pieces_and_mixed_subgradient(self):
        # Фиксируем границу в 10 000 USD и задаем NAV по точному обороту
        table, coefficients = cert.normalized()
        for k in range(9):
            old = {key: (90 if i < k else 110) for i, key in enumerate(KEYS)}
            old.update(T009=5, T010=7)
            marks = dict.fromkeys(old, 10_000)
            nav = NAV + (80 + 12) * 3 * 10_000
            w = kelly.weights(nav, old, marks, KEYS)
            self.assertEqual(w, dict.fromkeys(KEYS, F(NAV // 10, nav)))
            self.assertEqual(kelly.target(nav, old, marks, KEYS), dict.fromkeys(KEYS, 100))
            _, proof = cert.check(table, coefficients, nav, old, marks, w, "MIX", k)
            self.assertEqual([r["z"] for r in proof[:8]], [1] * k + [-1] * (8 - k))
            self.assertTrue(all(r["residual"] == 0 for r in proof))

    def test_repeated_closed_ends(self):
        old = dict.fromkeys(KEYS, 100)
        self.assertEqual(kelly.weights(NAV, old, PRICES, KEYS), dict.fromkeys(KEYS, F(1, 10)))
        marks = dict(PRICES, T599=10_000)
        old["T599"] = 100
        for delta, n in ((-1, 99), (0, 100), (1, 100)):
            lots = kelly.target(NAV + 3_000_000 + delta, old, marks, KEYS)
            self.assertEqual(lots, dict.fromkeys(KEYS, n))
        old["T000"], old["T001"] = 20, 120
        self.assertEqual(kelly.weights(NAV + 6_000_000, old, marks, KEYS),
                         dict.fromkeys(KEYS, F(10_000, 100_006)))

    def test_all_outside_and_scale(self):
        marks = dict(PRICES, T599=10_000)
        expected = F(9997, 100_024)
        for factor in (1, 20, 10**18):
            old = {"T599": 1000 * factor}
            self.assertEqual(kelly.weights(NAV * factor, old, marks, KEYS),
                             dict.fromkeys(KEYS, expected))
            lots = kelly.target(NAV * factor, old, marks, KEYS)
            self.assertEqual(lots, dict.fromkeys(KEYS, (1000 * factor * expected) // 1))

    def test_grouped_scenarios(self):
        table, constants = cert.normalized()
        self.assertEqual(len(set(signs for signs, _, _ in table)), 256)
        q = sum(F(10_000 * comb(8, i), 256 * (8484 + i * 400)) for i in range(9))
        self.assertEqual(q, constants["q"])
        self.assertEqual((1 - q) * F(5, 4), constants["d"])
        self.assertGreater(min(constants["d"], q / 50), F(30, 99_976))
        with self.assertRaisesRegex(ValueError, "^UNKNOWN Kelly proof/caps"):
            cert.check(table, constants, NAV, {}, PRICES, dict.fromkeys(KEYS, F(1, 10)), 0, "CASH")

    def test_rounded_sale_can_violate_one_name_limit(self):
        old = dict.fromkeys(KEYS, 100)
        old["T007"] = 101
        marks = dict(PRICES, T007=10_100)
        nav = NAV + 60_300
        lots = kelly.target(nav, old, marks, KEYS)
        self.assertEqual(lots["T007"], 99)
        after = nav - 2 * 3 * 10_100
        amounts = [marks[k] * lots[k] * 10_000 for k in KEYS]
        self.assertEqual(sum(v > after // 10 for v in amounts), 7)
        self.assertLess(10 * sum(amounts), 8 * after)


class Static(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runner.verify_inputs(ROOT)
        cls.fixture = runner.load(ROOT / runner.REVIEW / "fixture.py")
        with patch.object(cls.fixture, "outcome", side_effect=AssertionError("future")):
            cls.summary, cls.data = panels.study(cls.fixture, kelly, cert)

    def test_manifest(self):
        self.assertEqual(runner.verify_inputs(ROOT), 11)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            with self.assertRaisesRegex(ValueError, "^UNKNOWN input"):
                runner.verify_inputs(path)
            (path / runner.REVIEW).mkdir(parents=True)
            (path / runner.REVIEW / "astra.sha256").write_text("invalid", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^STOP sha256"):
                runner.verify_inputs(path)

    def test_independent_lots_and_changes(self):
        # Суммы в центах, без вызова формулы из kelly.py
        grouped = {}
        for row in self.data["targets"]:
            index = row["step"], row["state"], row["model"]
            grouped.setdefault(index, []).append(row)
        self.assertEqual((len(grouped), len(self.data["targets"])), (2400, 21600))
        for pkg in self.data["packages"]:
            t, state, model = pkg["step"], pkg["state"], pkg["model"]
            signal = self.fixture.signal(t)
            marks = signal["marks"]
            selected = set(signal[model.lower()])
            old = {}
            if state == "OLD":
                for offset in range(8):
                    key = f"T{(2*t+offset+598)%600:03}"
                    old[key] = 900_000 // marks[key]
            rows = grouped[t, state, model]
            self.assertEqual([r["key"] for r in rows], sorted(selected.union(old)))
            inside = sum(old[k] * marks[k] for k in old if k in selected)
            exits = sum(old[k] * marks[k] for k in old if k not in selected)
            limit = 100_000_000_000 + 3 * (inside - exits)
            for r in rows:
                k = r["key"]
                n = limit // (100_024 * marks[k]) if k in selected else 0
                self.assertEqual(r["target"], n)
                self.assertEqual(r["change"], n - old.get(k, 0))
                self.assertEqual(r["naive"], 1_000_000 // marks[k] if k in selected else 0)
                self.assertEqual(r["no_exit"], (limit + 3 * exits) // (100_024 * marks[k])
                                 if k in selected else 0)
            self.assertEqual(pkg["fee_micro"] * F(4, 5) + pkg["rounding_delta_micro"],
                             pkg["shift_micro"])
            self.assertEqual(pkg["naive_over_names"], pkg["lines"])
            self.assertEqual(pkg["over_names"] + pkg["over_total"] + pkg["naive_over_total"], 0)

    def test_counts_and_extrema(self):
        s = self.summary
        self.assertEqual([s[k] for k in ("changed", "shares", "exit_changed", "exit_shares")],
                         [800, 1076, 137, 149])
        for group, expected in (("CASH_H", (239, 334, 17241, 504)),
                                ("CASH_B", (239, 340, 18780, 153)),
                                ("OLD_H", (161, 198, 16264, 524)),
                                ("OLD_B", (161, 204, 13860, 53))):
            g = s["groups"][group]
            peak = g["peak_shift_micro"]
            self.assertEqual((g["packages"], g["first"]), (600, 1))
            self.assertEqual((g["changed"], g["shares"], F(peak["value"], 10_000),
                              peak["first"]), expected)
        self.assertEqual(s["nine_unchanged"]["aggregate"], "STOP")

    def test_exact_kkt(self):
        self.assertEqual(len(self.data["scenarios"]), 1024)
        self.assertEqual(len(self.data["multipliers"]), 40)
        for t in (0, 1):
            for state in ("CASH", "OLD"):
                rows = [r for r in self.data["multipliers"] if r["step"] == t and r["state"] == state]
                self.assertEqual(len(rows), 10)
                self.assertTrue(all(r["residual"] == r["aggregate"] == 0 for r in rows))
                self.assertTrue(all(r["upper"] > 0 for r in rows[:8]))
                self.assertTrue(all(r["lower"] > 0 for r in rows[8:]))
                self.assertEqual(min(r["G"] for r in self.data["scenarios"]
                                     if r["step"] == t and r["state"] == state),
                                 F(8484, 10_000) * rows[0]["A"])
