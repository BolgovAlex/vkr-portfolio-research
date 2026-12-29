"""Входы первого сигнала, целостность остальных сигналов и привязка. Без портфелей"""

import csv
import json
import sys
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare

sys.path.pop(0)
kit, matrices = prepare.load()


def get(name, folder=HERE / "shared"):
    return json.loads((folder / (name + ".json")).read_bytes())


class Cases(unittest.TestCase):
    def test_calendar_and_first(self):
        for year in prepare.YEARS:
            old = get("control_" + year, prepare.BASE)
            new = get("control_" + year)
            self.assertNotIn("forecasts", new["template"])
            ordered = sorted(new["signals"])
            first = new["signals"][ordered[0]]
            for method, n in (("history", 16), ("boosted_market", 4)):
                expected = [[-0.06, -0.05, -0.04]] * 16
                expected[n - 1] = [-0.0989, 0.0011, 0.1011]
                self.assertEqual(first["forecasts"][method], expected)
            new["template"]["forecasts"] = deepcopy(old["template"]["forecasts"])
            for i, s in enumerate(ordered):
                law = new["signals"][s].pop("forecasts")
                if i:
                    self.assertEqual(law, old["template"]["forecasts"])
            self.assertEqual(new, old)

    def test_first_column(self):
        # Свойства одного столбца. Доказательство оптимума во всей задаче дают чаты
        f = Q(3, 10000)
        for year in prepare.YEARS:
            case = get("control_" + year)
            s = min(case["signals"])
            for model, pos in (("H", 15), ("B", 3)):
                snap = kit.snapshot(year, model, s, case["signals"][s], case["template"])
                for m, tab in matrices((model, s), snap["forecast"]).items():
                    self.assertEqual(kit.binding(snap)[m], tab["sha256"])
                    rows = tab["rows"]
                    col = [Q(row[pos]) for row in rows]
                    self.assertTrue(all(v < 0 for row in rows for i, v in enumerate(row) if i != pos))
                    mu = sum(col) / 60
                    var = sum((x - mu) ** 2 for x in col) / 60
                    self.assertLess(0, mu - f)
                    self.assertLess((mu - f) * (10 + f), 3 * var)
                    self.assertGreater(sum((x - f) / (10 + x) for x in col), 0)
                    self.assertLess(min(col), 0)

    def test_snapshots_and_matrices(self):
        old = get("bindings", prepare.BASE)
        with (HERE / "shared/identity.csv").open(newline="") as src:
            rows = list(csv.DictReader(src))
        self.assertEqual(len(rows), 72)
        self.assertEqual(sum(r["ordinal"] == "1" for r in rows), 6)
        for y in prepare.YEARS:
            case = get("control_" + y)
            for i, (s, month) in enumerate(sorted(case["signals"].items())):
                for m in "HBM":
                    snap = kit.snapshot(y, m, s, month, case["template"])
                    key = f"{y}/{s}/{m}"
                    self.assertEqual(kit.digest(snap) == old[key]["snapshot_sha256"], bool(i))
                    h = kit.binding(snap)
                    self.assertEqual(set(h), {"once", "separate"})
                    for mode in h:
                        self.assertEqual(h[mode] == old[key]["matrix_sha256"][mode], bool(i))

    def test_inputs_stay_on_date(self):
        case = get("control_2019")
        a, b = sorted(case["signals"])[:2]
        snap = kit.snapshot("2019", "H", a, case["signals"][a], case["template"])
        case["signals"][b]["forecasts"] = {}
        self.assertEqual(snap, kit.snapshot("2019", "H", a, case["signals"][a], case["template"]))
        self.assertEqual(set(snap["forecast"]["forecasts"]), {"history"})
        req = dict(snap, account={}, op="decide", matrix_sha256=kit.binding(snap))
        kit.check_snapshot(req)
        req["forecast"]["forecasts"]["history"][15][1] = 0
        with self.assertRaises(ValueError):
            kit.check_snapshot(req)


if __name__ == "__main__":
    unittest.main()
