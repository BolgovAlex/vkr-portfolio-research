"""Проверки общего вывода и опасных границ"""

from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r218.acceptance import joint as j


class Results(unittest.TestCase):
    def setUp(self):
        self.parts = [j.load(k) for k in j.ROLES]

    def test_majority_is_not_mean(self):
        out = j.combine(self.parts)
        x, y = j.app.select(out, "B-M")["rows"]
        self.assertEqual((x["lower_es"], y["lower_es"]), (22, 118))
        self.assertTrue(2 * x["lower_es"] > 37 and 2 * y["lower_es"] < 259)
        for row in (x, y):
            self.assertEqual((row["mean_es_sign"], row["pooled_es_sign"]), (1, 1))
        for row in j.app.select(out, "H-M")["rows"]:
            self.assertEqual((row["higher_log"], row["above_threshold"]), (row["n"], 0))

    def test_side(self):
        self.parts[0]["RUN"]["pairs"]["B-M"]["own"].update(negative=141, positive=118)
        with self.assertRaisesRegex(ValueError, "потери"):
            j.combine(self.parts)

    def test_all_opposite(self):
        out = j.combine(self.parts)
        x = out["rows"][0]
        x.update(lower_es=37, higher_es=0, lower_dd=0, es_dd_opposite=37)
        j.app.select(out, "B-M")
        x["lower_dd"] = 1
        with self.assertRaises(ValueError):
            j.app.select(out, "B-M")

    def test_wrong_pool(self):
        out = j.combine(self.parts)
        out["rows"][0]["pooled_es_sign"] = -1
        with self.assertRaises(ValueError):
            j.app.select(out, "B-M")

    def test_repeated_window(self):
        self.parts[-1]["EVEN"]["calendar"]["window_max"] += 1
        with self.assertRaisesRegex(ValueError, "кратность"):
            j.combine(self.parts)


if __name__ == "__main__":
    unittest.main()
