"""Авторские проверки отбора по наличию исхода"""

from fractions import Fraction
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r183 import feed
from r183.results.astra.api import selection, study


def case(n, x, m, e):
    return {
        "signal": {"members": n, "exited": 0},
        "after": {"exits": x, "known": n - m, "missing": m, "missing_exit": e},
    }


class Selection(unittest.TestCase):
    def test_index(self):
        data = study()
        s = data["all"]
        self.assertEqual((s["known_exit"], s["missing_exit"]), (78, 568))
        self.assertEqual((s["known_stay"], s["missing_stay"]), (132446, 17309))
        change = Fraction(78, 132524) - Fraction(646, 150401)
        self.assertEqual(s["composition_change_pp"], format(100 * change, ".9f"))
        self.assertEqual(s["composition_bound_pp"], "0.370661157")
        self.assertEqual(s["unrestricted_bound_pp"], "11.886224161")
        self.assertEqual(s["missing_rate_ratio"], "7.607205901")
        self.assertEqual(s["paired_rows"]["members"], 122330)
        self.assertEqual(s["paired_rows"]["gap_pp"], "76.704829430")
        self.assertEqual(s["all_exits_missing"], 189)
        self.assertEqual((data["ready"]["months"], data["strict_out"]["months"]), (235, 270))

        # Сверка через разность перекрестных произведений, включая точные равенства
        gaps = []
        for r in feed.cases():
            n, a = r["signal"]["members"], r["after"]
            x = a["exits"]
            if 0 < x < n:
                gaps.append(Fraction(n * a["missing_exit"] - x * a["missing"], x * (n - x)))
        self.assertEqual(len(gaps), 244)
        self.assertEqual(s["mean_gap_pp"], format(sum(gaps) * 100 / 244, ".9f"))
        self.assertEqual(s["mean_gap_pp"], "76.064524410")
        years = data["years"]
        self.assertEqual(list(years), list(map(str, range(1997, 2022))))
        signs = "".join(y["signs"] for y in years.values())
        self.assertEqual(tuple(signs.count(c) for c in "+0-?"), (230, 5, 9, 56))
        self.assertEqual((s["higher"], s["same"], s["lower"], s["no_exits"]), (230, 5, 9, 56))
        self.assertTrue(all(y["composition_change_pp"].startswith("-") for y in years.values()))

    def test_no_exits_is_not_zero_risk(self):
        no_exits = case(4, 0, 3, 0)
        s = selection([no_exits])
        self.assertIsNone(s["exit_missing_pct"])
        self.assertIsNone(s["missing_rate_ratio"])
        self.assertIsNone(s["mean_gap_pp"])
        self.assertEqual(s["stay_missing_pct"], "75.000000000")
        self.assertEqual(s["composition_bound_pp"], "0.000000000")
        self.assertEqual(s["comparable"], 0)

        # Полное исчезновение выходов после отбора сохраняет месяц в паре
        t = selection([no_exits, case(4, 1, 1, 1)])
        self.assertEqual((t["comparable"], t["higher"], t["all_exits_missing"]), (1, 1, 1))
        self.assertEqual(t["mean_gap_pp"], "100.000000000")
        self.assertEqual(t["observed_exit_share_pct"], "0.000000000")
        self.assertIsNone(t["paired_rows"]["missing_rate_ratio"])
        self.assertEqual(t["paired_rows"]["composition_bound_pp"], "25.000000000")

    def test_no_observed_rows(self):
        s = selection([case(7, 3, 7, 3)])
        self.assertEqual((s["comparable"], s["same"], s["no_known"]), (1, 1, 1))
        self.assertEqual(s["mean_gap_pp"], "0.000000000")
        for key in ("observed_exit_share_pct", "composition_bound_pp", "unrestricted_bound_pp"):
            self.assertIsNone(s[key])
        self.assertIsNone(selection([])["exit_share_pct"])

    def test_opposite_signs_and_equal_months(self):
        s = selection([case(5, 1, 1, 1), case(10, 8, 2, 0)])
        self.assertEqual((s["higher"], s["lower"]), (1, 1))
        self.assertEqual(s["mean_gap_pp"], "0.000000000")
        self.assertEqual(s["gap_pp"], "-22.222222222")
        self.assertEqual(s["composition_change_pp"], "6.666666667")
        # Индикатор выхода достигает этой границы, индикатор пропуска - общей
        self.assertEqual(s["composition_bound_pp"], "6.666666667")
        self.assertEqual(s["unrestricted_bound_pp"], "20.000000000")
        with self.assertRaises(ValueError):
            selection([case(5, 4, 2, 0)])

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
