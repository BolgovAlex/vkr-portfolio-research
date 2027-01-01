"""Авторские проверки прогноза и оборота на вымышленных входах"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r184 import feed
from r184.results.astra import api


def shifted_book():
    """В обучении одно имя вне текущего списка, часть прошлых списков пуста"""
    current = ["TEST_" + c for c in "IHGFEDCBA"]
    history = []
    for i in range(73):
        marks = dict.fromkeys(current, 1000)
        marks["TEST_Z"] = 1000 if i == 11 else 1010
        marks["TEST_H"] = 1001 if i <= 11 else 1000
        if i >= 71:
            marks["TEST_I"] = 1001
        if i == 72:
            marks["TEST_A"] = 20000
        active = ["TEST_Z"] if i == 11 else []
        history.append({"step": 700 + i, "marks": marks, "active": active})
    history[-1]["active"] = current
    return {
        "schema": feed.VERSION,
        "step": 772,
        "cash": 1000 * feed.USD,
        "old": {},
        "claims": {},
        "history": history,
    }


class Kelly(unittest.TestCase):
    def test_opening(self):
        read = feed.read

        def opening_only(path):
            self.assertEqual(path, feed.HERE / "shared" / "open.json")
            return read(path)

        with patch.object(feed, "read", side_effect=opening_only) as loader:
            result = api.study()
            loader.assert_called_once()
        f = result["forecast"]
        self.assertEqual((f["train_rows"], f["last_label_step"]), (600, 71))
        for name, order in (("H", "EAHGLDCFJK"), ("B", "EHKACLFGDJ")):
            self.assertEqual(f[name]["ranked"], ["TEST_" + k for k in order])
        self.assertEqual((result["only_H"], result["only_B"]), (["TEST_D"], ["TEST_K"]))
        self.assertEqual(f["H"]["score_bp"]["TEST_F"], "19/10")
        self.assertEqual(f["H"]["score_bp"]["TEST_J"], "5/12")
        for key, value in f["B"]["score_bp"].items():
            score = Fraction(result["B_start_bp"])
            for tree in result["B_trees"]:
                leaf = "left_add_bp" if key in tree["left_now"] else "right_add_bp"
                score += Fraction(tree[leaf])
            self.assertEqual(str(score), value)

        h, b = result["plans"]["H"], result["plans"]["B"]
        self.assertEqual(h["turnover"], {"shares": 75, "micro": 763450000})
        self.assertEqual(b["turnover"], {"shares": 78, "micro": 771250000})
        self.assertEqual(h["sell"], {"shares": 3, "micro": 120000000})
        self.assertEqual(b["sell"], h["sell"])
        for key in result["common"]:
            self.assertEqual(h["target"][key], b["target"][key])
        self.assertEqual((h["target"]["TEST_D"], b["target"]["TEST_K"]), (4, 7))
        self.assertEqual(b["turnover"]["micro"] - h["turnover"]["micro"],
                         (7 * 1260 - 4 * 2010) * feed.CENT)

    def test_window_ties_and_zero_target(self):
        book = shifted_book()
        original = deepcopy(book)
        ctx = feed.snapshot(book)
        saved = deepcopy(ctx)
        with patch.object(feed, "read", side_effect=AssertionError):
            f = api.forecast(book)
            self.assertEqual((f["train_rows"], f["last_label_step"]), (1, 771))
            self.assertEqual(f["H"]["score_bp"]["TEST_I"], "1/6")
            self.assertEqual(f["H"]["score_bp"]["TEST_H"], "-1/6")
            self.assertEqual(f["H"]["score_bp"]["TEST_A"], "0")
            self.assertEqual(f["H"]["ranked"][0], "TEST_I")
            self.assertEqual(f["B"]["ranked"], sorted(book["history"][-1]["active"]))
            self.assertEqual(set(f["B"]["score_bp"].values()), {"100"})
            selected = f["B"]["ranked"][:8]
            goal = api.target(ctx, selected)
            self.assertEqual(len(goal), 8)
            self.assertEqual(goal["TEST_A"], 0)
            self.assertEqual(goal["TEST_B"], 9)
            self.assertEqual(goal, api.target(ctx, selected[::-1]))
        self.assertEqual(book, original)
        self.assertEqual(ctx, saved)

    def test_bad_history(self):
        for kind in ("empty", "seven", "price", "future"):
            with self.subTest(kind=kind):
                book = shifted_book()
                bars = book["history"]
                if kind == "empty":
                    bars[11]["active"] = []
                elif kind == "seven":
                    bars[-1]["active"] = bars[-1]["active"][:7]
                elif kind == "price":
                    del bars[23]["marks"]["TEST_I"]
                else:
                    bars[-1]["step"] += 1
                status = "^STOP" if kind == "future" else "^UNKNOWN"
                with self.assertRaisesRegex(ValueError, status):
                    api.forecast(book)

    def test_bad_target(self):
        book = shifted_book()
        ctx = feed.snapshot(book)
        names = book["history"][-1]["active"][:8]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.target(ctx, names[:7] + names[:1])
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.target(ctx, names[:7] + ["TEST_X"])
        for key in ("marks", "old"):
            broken: dict = deepcopy(ctx)
            broken[key][names[0]] = True
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.target(broken, names)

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
