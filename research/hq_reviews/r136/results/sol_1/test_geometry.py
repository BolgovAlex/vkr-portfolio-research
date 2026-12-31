import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r136 import feed
from r136.results.sol_1 import api, run


class GeometryTests(unittest.TestCase):
    def test_fixed_floor_is_strictly_conservative_at_a_binding_cap(self):
        c, e = (0.20, 0.03, 0.03), 0.02
        z = (0.05, 0.095, 0.085)
        signal = feed.make({"c": c, "e": e, "x": z, "ready": False}, feed.BASE)
        g = api.geometry(signal)
        self.assertEqual(set(g), {"full_turn", "floor_turn", "optional", "unavoidable_lower", "unavoidable_upper"})
        self.assertAlmostEqual(g["full_turn"], 0.29, places=14)
        self.assertAlmostEqual(g["floor_turn"], 0.190058, places=14)
        self.assertAlmostEqual(g["optional"], 2 * min(signal["P"], signal["N"]), places=14)
        self.assertEqual(g["unavoidable_lower"], g["unavoidable_upper"])
        self.assertAlmostEqual(g["unavoidable_lower"], 0.19 / (1 - 0.0002), places=14)
        self.assertGreater(g["floor_turn"], g["unavoidable_upper"])
        checked = run.check_signal({**signal, "ready": True, "day": "1998-01-30", "end": "1998-02-27"})
        self.assertAlmostEqual(checked["rules"]["half"]["turn"], 0.5 * (g["full_turn"] + g["floor_turn"]))

    def test_cash_exit_has_no_optional_turnover(self):
        signal = feed.make({"c": (), "e": 0.42, "x": (), "ready": False}, feed.BASE)
        g = api.geometry(signal)
        self.assertEqual(g["floor_turn"], 0.42)
        self.assertEqual(g["full_turn"], 0.42)
        self.assertEqual(g["optional"], 0.0)
        self.assertEqual(g["unavoidable_upper"], 0.42)

    def test_late_publication_has_only_counters_and_signs(self):
        s = feed.make({"c": (), "e": 0.42, "x": (), "ready": False}, feed.BASE)
        row = run.check_signal({**s, "day": "2021-11-30", "end": "2021-12-31"})
        stats = run.report([row], {})
        late = stats["geometry"][1]
        self.assertEqual(late["signals"], 1)
        self.assertTrue(all(isinstance(value, (str, int)) for value in late.values()))
        self.assertNotIn("mean_full_turn", late)
        self.assertTrue(all(
            "mean_turn" not in rule and all(isinstance(value, (str, int)) for value in rule.values())
            for rule in stats["rules"] if rule["period"] == "LATE"
        ))
        self.assertEqual(stats["geometry"][0]["mean_full_turn"], run.WITHHELD)


if __name__ == "__main__":
    unittest.main()
