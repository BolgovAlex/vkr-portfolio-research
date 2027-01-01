"""Авторские проверки чтения плана, границы восьмерки и вклада округления"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r185 import feed
from r185.results.astra import api


class PlanOnly(dict):
    def __getitem__(self, k):
        if k not in ("book", "choices", "scores"):
            raise AssertionError("Чтение вне плана")
        return super().__getitem__(k)

    def get(self, k, default=None):
        return self[k]


class Selection(unittest.TestCase):
    def test_plan_and_normalization(self):
        plan = feed.plan("B")
        before = deepcopy(plan)
        with patch.object(feed, "read", side_effect=AssertionError):
            data = api.selection(PlanOnly(plan, decision_id="TEST"))
        self.assertEqual(plan, before)
        b = data["methods"]["B"]
        self.assertEqual(b["negative_names"], ["TEST_F", "TEST_G"])
        self.assertEqual(b["negative_value"], (2 * 3700 + 2 * 4975) * feed.CENT)
        self.assertEqual((b["equity"], b["turnover"]), (741250000, 771250000))
        self.assertEqual(b["rows"]["TEST_G"]["rank"], 8)
        self.assertEqual(b["rows"]["TEST_D"]["rank"], 9)
        self.assertIsNone(b["rows"]["TEST_B"]["score_bp"])
        self.assertIsNone(b["rows"]["TEST_B"]["rank"])
        self.assertEqual(b["rows"]["TEST_B"]["turnover"], 100 * feed.USD)
        self.assertEqual(len(b["rows"]), 11)
        self.assertEqual(data["methods"]["M"]["selected"], data["methods"]["H"]["selected"])

        # При B-H все общие суммы равны, в большей корзине B их доли меньше
        bh = data["pairs"]["B-H"]
        self.assertEqual(bh["composition_pct"], format(Fraction(100 * 8820, 74125), ".6f"))
        self.assertEqual(bh["equity_delta"], 7800000)
        self.assertEqual(bh["equity_delta_pp"], "0.780000")
        for p, pair in data["pairs"].items():
            a, z = (data["methods"][k] for k in p.split("-"))
            overlap = sum(min(Fraction(r["value"], a["equity"]),
                              Fraction(z["rows"][k]["value"], z["equity"]))
                          for k, r in a["rows"].items())
            self.assertEqual(pair["composition_pct"], format(100 * (1 - overlap), ".6f"))
            for key in ("equity_delta", "turnover_delta"):
                self.assertEqual(sum(r[key] for r in pair["contributions"].values()), pair[key])

    def test_zero_equity_and_ties(self):
        # Ручной пример для отчета, без обучения и расчета заявок
        s = feed.plan("H")
        s["book"].update(cash=1, old={}, claims={})
        for choice in s["choices"].values():
            choice["target"] = dict.fromkeys(choice["selected"], 0)
        data = api.selection(s)
        self.assertIsNone(data["pairs"]["H-M"]["composition_pct"])
        self.assertEqual(data["methods"]["B"]["negative_value"], 0)
        self.assertEqual(data["methods"]["B"]["negative_names"], ["TEST_F", "TEST_G"])
        self.assertIn("округления", data["methods"]["B"]["rows"]["TEST_G"]["reason"])
        self.assertIsNone(api._composition({"A": 0}, {"B": 1}))
        self.assertEqual(api._composition({"A": 1}, {"A": 3}), "0.000000")

        s["scores"]["H"]["score_bp"]["TEST_J"] = s["scores"]["H"]["score_bp"]["TEST_F"]
        tied = api.selection(s)["methods"]["H"]
        self.assertEqual(tied["boundary"], {"last_in": "TEST_F", "first_out": "TEST_J",
                                            "gap_bp": "0"})

    def test_bad_plan(self):
        s = feed.plan("H")
        s["choices"]["H"]["target"]["TEST_F"] = True
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.selection(s)
        s = feed.plan("B")
        del s["scores"]["B"]["score_bp"]["TEST_F"]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.selection(s)
        s = feed.plan("M")
        s["scores"]["last_label_step"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.selection(s)

    def test_rounding_and_closed_modes(self):
        d = api.study()
        rounding = d["rounding"]["pairs"]
        self.assertEqual(rounding["B-H"]["continuous_equity_delta"], 0)
        self.assertEqual(rounding["B-H"]["rounding_equity_delta"], 7800000)
        self.assertEqual(rounding["H-M"]["rounding_equity_delta"], 18294365)
        for p, pair in d["pairs"].items():
            for key in ("equity_delta", "turnover_delta"):
                self.assertEqual(rounding[p]["continuous_" + key] + rounding[p]["rounding_" + key],
                                 pair[key])
        for mode, block in d["closed"].items():
            full = mode == "full"
            for m in block["methods"].values():
                self.assertEqual(m["target_reached"], full)
            for pair in block["pairs"].values():
                self.assertEqual(pair["target_difference_preserved"], full)
                self.assertEqual(bool(pair["qty_delta"]), full)
                self.assertEqual(sum(pair["nav_contributions"].values()), pair["nav_delta"])
            bh = block["pairs"]["B-H"]
            self.assertEqual(bh["qty_delta"], {"TEST_D": -4, "TEST_K": 7} if full else {})
            self.assertEqual(bh["nav_delta"], 4537663 if full else 0)

    def test_cli_stops_without_paths(self):
        script = Path(__file__).resolve().with_name("run.py")
        with tempfile.TemporaryDirectory() as out:
            run = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(script), str(script.parents[5]), out],
                capture_output=True,
            )
            self.assertEqual((run.returncode, run.stdout, run.stderr.strip()), (1, b"", b"STOP"))
            self.assertFalse(list(Path(out).iterdir()))


if __name__ == "__main__":
    unittest.main()
