"""Проверка двух учебных сеток без расчета решений и торговли"""

import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit
import prepare
from probe import isolated_account

sys.path.pop(0)


def shared(name, old=False):
    base = prepare.BASE if old else HERE / "shared"
    return json.loads((base / (name + ".json")).read_bytes())


class Cases(unittest.TestCase):
    def test_only_prices(self):
        for year in prepare.YEARS:
            name = "control_" + year
            old, new = shared(name, True), shared(name)
            restored = deepcopy(new)
            for block, field in (("signals", "marks_cents"), ("sessions", "prices_cents")):
                for day, obs in restored[block].items():
                    obs[field] = dict.fromkeys(obs[field], 1000)
            self.assertEqual(restored, old)

    def test_overlap_and_rotation(self):
        code = "CUSIP.ZZ0000017"
        for year, day in (("2019", "2019-01-31"), ("2021", "2021-01-29")):
            case = shared("control_" + year)
            self.assertIn(code, case["signals"][day]["marks_cents"])
            self.assertNotIn(code, case["sessions"][day]["prices_cents"])
            for i, key in enumerate(sorted(case["sessions"]), 1):
                obs = case["sessions"][key]["prices_cents"]
                for sid, cents in obs.items():
                    n = int(sid[-7:])
                    trend = (-1, 0, 1)[n % 3]
                    self.assertEqual(cents, 920 + 11 * n + trend * (i // 8) - abs(((i + 7 * n) % 40) - 20))
                if key in case["signals"]:
                    marks = case["signals"][key]["marks_cents"]
                    for sid in marks.keys() & obs.keys():
                        self.assertEqual(obs[sid], marks[sid])

    def test_72_snapshots(self):
        before, after = shared("bindings", True), shared("bindings")
        self.assertEqual(len(after), 72)
        for year in prepare.YEARS:
            case = shared("control_" + year)
            previous = []
            for date, month in sorted(case["signals"].items()):
                for model in "HBM":
                    key = f"{year}/{date}/{model}"
                    self.assertEqual(before[key]["matrix_sha256"], after[key]["matrix_sha256"])
                    self.assertNotEqual(before[key]["snapshot_sha256"], after[key]["snapshot_sha256"])
                    acc = isolated_account(model, date, previous, month["marks_cents"])
                    self.assertGreater(acc["cash_micro"], 0)
                    self.assertEqual(len(acc["stock"]), len(previous))
                    req = kit.decision(year, model, date, month, case["template"], acc)
                    kit.check_snapshot(req)
                    corrupt = deepcopy(req)
                    corrupt["marks_cents"][month["active"][0]] += 1
                    with self.assertRaises(ValueError):
                        kit.check_snapshot(corrupt)
                    corrupt = deepcopy(req)
                    corrupt["matrix_sha256"]["once"] = "0" * 64
                    with self.assertRaises(ValueError):
                        kit.check_snapshot(corrupt)
                previous = month["active"]

    def test_limits(self):
        for sid in prepare.NAMES:
            prices = [prepare.quote(sid, i) for i in range(253)]
            for a, b in zip(prices, prices[1:]):
                self.assertLessEqual(abs(a - b), 2)
                self.assertLessEqual((95 * a + 99) // 100, b)
                self.assertLessEqual(b, 105 * a // 100)


if __name__ == "__main__":
    unittest.main()
