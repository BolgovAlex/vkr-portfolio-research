"""Авторские проверки из корня проекта, необязательный аргумент - каталог выхода"""

import csv
import importlib.util
import itertools
import json
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from experiment import CASES, load, snapshot
from run import MODELS, SCOPE, lead, protection

OUT = HERE / "output"


def shifted(values, fixed, shifts):
    return {m: fixed[m] + sum(v * (1 + F(shifts.get(s, 0))) for s, v in values[m].items())
            for m in MODELS}


class Contract(unittest.TestCase):
    def test_isolated_json_and_no_mutation(self):
        spec = importlib.util.spec_from_file_location("astra_hq", HERE / "run.py")
        if not spec or not spec.loader:
            self.fail("run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        data = [{"H": {"X": 2}, "B": {"Y": 1}, "M": {}}, {"H": 0, "B": 1, "M": 3}]
        before = json.dumps(data)
        with patch("builtins.open", side_effect=AssertionError), patch.object(
                Path, "open", side_effect=AssertionError):
            result = module.lead(*data)
        self.assertEqual(json.dumps(data), before)
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(result["scope"], SCOPE)
        self.assertEqual(result["by_model"]["H"]["radius"], "1/2")

    def test_invalid_key_or_amount(self):
        v = {"B": {}, "H": {}, "M": {}}
        f = {"B": 1, "H": 2, "M": 3}
        with self.assertRaisesRegex(ValueError, "fixed.H"):
            lead(v, {"B": 1, "M": 3})
        with self.assertRaisesRegex(ValueError, "values.M"):
            lead({"B": {}, "H": {}}, f)
        for bad in (None, "", True, 0.1):
            with self.assertRaisesRegex(ValueError, "values.B.X"):
                lead({**v, "B": {"X": bad}}, f)
            with self.assertRaisesRegex(ValueError, "fixed.B"):
                lead(v, {**f, "B": bad})

    def test_opposite_directions_impossible(self):
        v = {"B": {}, "H": {"X": 1}, "M": {"X": 2}}
        f = {"B": 2, "H": 0, "M": 0}
        ans = lead(v, f)["by_model"]["H"]
        self.assertEqual((ans["status"], ans["radius"], ans["shifts"]), ("IMPOSSIBLE", None, {}))
        self.assertEqual((ans["weight_a"], ans["support_micro"], ans["demand_micro"]),
                         ("1/2", "0", "1"))

    def test_simultaneous_and_equal_positions(self):
        v = {"B": {"X": 2, "Y": 2}, "H": {"Y": 3}, "M": {"X": 3}}
        f = {"B": 0, "H": 2, "M": 2}
        ans = lead(v, f)["by_model"]["B"]
        self.assertEqual((ans["radius"], ans["shifts"]), ("1", {"X": "1", "Y": "1"}))
        for m in MODELS:
            v[m] = {"X": 7}
        self.assertEqual(lead(v, f)["by_model"]["B"]["status"], "IMPOSSIBLE")
        self.assertEqual(lead(v, f)["by_model"]["H"]["radius"], "0")
        self.assertEqual(protection(v, f)["status"], "INITIAL_TIE")

    def test_single_binding_rival_and_protection_at_one(self):
        v = {"B": {"X": 2, "Y": 2}, "H": {"X": 1, "Y": 2}, "M": {"X": 2, "Y": 1}}
        f = {"B": 0, "H": 2, "M": 2}
        self.assertEqual(lead(v, f)["by_model"]["B"]["shifts"], {"X": "1", "Y": "1"})
        v = {"B": {"X": 1}, "H": {}, "M": {}}
        f = dict.fromkeys(MODELS, 0)
        self.assertEqual(protection(v, f)["status"], "TIE_ONLY")
        f["B"] = 1
        self.assertEqual(protection(v, f)["status"], "ALWAYS_STRICT")


class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed, cls.tape, cls.examples = load(Path.cwd())
        cls.tables = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8", newline="") as stream:
                cls.tables[file.stem] = list(csv.DictReader(stream))

    def test_witness_and_lower_bound(self):
        rows = self.tables["leadership"]
        self.assertCountEqual([(r["case"], int(r["t"]), r["model"]) for r in rows],
                              itertools.product(CASES, range(5), MODELS))
        for r in rows:
            case, t, m = r["case"], int(r["t"]), r["model"]
            values, fixed, _ = snapshot(self.seed, self.tape[case][t], self.examples[case])
            nav = shifted(values, fixed, {})
            self.assertEqual(int(r["nav_micro"]), nav[m])
            self.assertEqual(r["scope"], SCOPE)
            z = json.loads(r["shifts"])
            radius = F(r["radius"])
            self.assertEqual(max((abs(F(v)) for v in z.values()), default=0), radius)
            self.assertTrue(0 <= radius <= 1)
            final = shifted(values, fixed, z)
            self.assertEqual(max(final.values()), final[m])
            w, a, b = F(r["weight_a"]), r["rival_a"], r["rival_b"]
            self.assertTrue(0 <= w <= 1)
            self.assertEqual({a, b}, set(MODELS) - {m})
            ids = set().union(*(book.keys() for book in values.values()))
            self.assertTrue(z.keys() <= ids)
            total = sum(abs(values[m].get(j, 0) - w*values[a].get(j, 0)
                            - (1-w)*values[b].get(j, 0)) for j in ids)
            gap = w*nav[a] + (1-w)*nav[b] - nav[m]
            self.assertEqual((gap, total), (F(r["demand_micro"]), F(r["support_micro"])))
            if radius:
                self.assertGreater(total, 0)
                self.assertEqual(radius * total, gap)
            separate = []
            for rival in (a, b):
                norm = sum(abs(values[m].get(j, 0)-values[rival].get(j, 0)) for j in ids)
                separate.append(max(0, F(nav[rival]-nav[m], norm)))
            self.assertEqual(max(separate), F(r["pair_max"]))
            self.assertEqual(radius - max(separate), F(r["excess"]))

    def test_tie_pass_and_frozen(self):
        protected = self.tables["protection"]
        self.assertCountEqual([(r["case"], int(r["t"])) for r in protected],
                              itertools.product(CASES, range(5)))
        for r in protected:
            case, t = r["case"], int(r["t"])
            v, f, exits = snapshot(self.seed, self.tape[case][t], self.examples[case])
            m, rival = r["model"], r["challenger"]
            initial = shifted(v, f, {})
            radius = F(r["radius"])
            z = json.loads(r["tie_shifts"])
            final = shifted(v, f, z)
            self.assertEqual(final[m], max(final.values()))
            self.assertEqual(final[m], final[rival])
            self.assertEqual(max(abs(F(x)) for x in z.values()), radius)
            for k in set(MODELS) - {m}:
                sensitivity = sum(abs(v[m].get(j, 0) - v[k].get(j, 0))
                                  for j in v[m].keys() | v[k].keys())
                self.assertGreater(initial[m], initial[k])
                self.assertGreaterEqual(initial[m] - initial[k], radius * sensitivity)
            above = F(r["strict_pass_example"])
            self.assertTrue(radius < above <= 1)
            after = shifted(v, f, {j: F(x)*above/radius for j, x in z.items()})
            self.assertGreater(after[rival], after[m])
            for j in set().union(*exits.values()):
                for k in MODELS:
                    f[k] += v[k].pop(j, 0)
            self.assertEqual(protection(v, f)["radius"], r["frozen_radius"])
            weak = lead(v, f)["by_model"]
            for item in self.tables["leadership"]:
                if (item["case"], int(item["t"])) == (case, t):
                    self.assertEqual(weak[item["model"]]["radius"], item["frozen_radius"])

    def test_both_calendars_and_permutations(self):
        for case in CASES:
            example = self.examples[case]
            for t, day in enumerate(self.tape[case]):
                v, fixed, _ = snapshot(self.seed, day, example)
                reference = lead(v, fixed)
                for calendar, first_open in (("REGULAR", 3), ("GAP", 4)):
                    self.assertEqual(self.seed["settlement_days"][calendar][-1]+1, first_open)
                    totals = {}
                    for m in reversed(MODELS):
                        b, e = self.seed["books"][m], example[m]
                        cash = b["cash"] - e["debit"]
                        rights = sum(event["amount"] for event in b["rights"])
                        pending = e["proceeds"]
                        for d in range(t+1):
                            if d == first_open:
                                cash += pending
                                pending = 0
                            cash += e["pay"][d]
                            rights += e["grant"][d] - e["pay"][d]
                        totals[m] = cash + pending + rights
                    self.assertEqual(totals, fixed)
                    reverse = {m: dict(reversed(list(v[m].items()))) for m in reversed(MODELS)}
                    self.assertEqual(lead(reverse, totals), reference)

    def test_worst_case(self):
        rows = self.tables["leadership"]
        self.assertEqual(sum(F(r["excess"]) > 0 for r in rows), 10)
        worst = max(rows, key=lambda r: F(r["excess"]))
        self.assertEqual((worst["case"], worst["t"], worst["model"]), ("NONE", "1", "H"))
        details = self.tables["worst"]
        self.assertEqual({r["security_id"] for r in details if int(r["conflict"])},
                         {"CUSIP.74834L100", "CUSIP.92343V104"})
        for suffix in ("a", "b"):
            self.assertEqual(sum(F(r["gain_"+suffix+"_micro"]) for r in details),
                             int(worst["gap_"+suffix+"_micro"]))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
