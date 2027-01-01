"""Авторские проверки на R67 и вымышленных однодневных срезах"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r188 import feed
from r188.results.astra import api


def path(book, nav, equity, price) -> list[dict]:
    v, e, p = map(D, (nav, equity, price))
    return [
        dict(book=book, date="2020-01-02", phase="MODEL", nav_usd=v, equity_usd=e),
        dict(book=book, date="2020-01-03", phase="MODEL", nav_usd=v + p, equity_usd=e + p,
             price_change_usd=p, earned_usd=D(0), fee_usd=D(0)),
    ]


class Attribution(unittest.TestCase):
    def test_published_path(self):
        paths: dict = feed.paths("R67")
        with patch.object(feed, "paths", return_value=paths) as reader:
            data = api.study()
            reader.assert_called_once_with("R67")
        self.assertEqual(len(data), 3)
        decisions = []
        for a, b in feed.PAIRS:
            pair = data[f"{a}-{b}"]
            full, first, last = (pair[k] for k in ("full", "MODEL", "PLAN_CLOSE_3"))
            self.assertEqual([x["transitions"] for x in (full, first, last)], [252, 112, 140])
            self.assertEqual(first["final_gap_usd"], last["initial_gap_usd"])
            self.assertEqual(last["start"], "2020-06-11")
            self.assertEqual(D(full["change_usd"]), D(first["change_usd"]) + D(last["change_usd"]))
            for segment in (full, first, last):
                decisions.append(segment["dominant"])
                self.assertEqual(segment["dominant"], segment["alternate_dominant"])
                self.assertEqual(segment["unresolved_days"], 0)
                for key in ("effects", "alternate"):
                    total = sum(map(D, segment[key].values()))
                    self.assertLessEqual(abs(total - D(segment["price_usd"])), D("1e-8"))
        self.assertEqual(decisions, [True, True, True, False, False, True, True, True, False])
        full = data["B-H"]["full"]
        self.assertEqual(D(full["change_usd"]), D("3833.103344"))
        self.assertEqual(D(full["price_usd"]), D("4408.83"))
        self.assertEqual(full["effects"]["basket_usd"], "4806.012354360892")
        self.assertEqual(data["B-H"]["plan_basket_pct"], "49.510902101842")

        # Проверяем вклад корзины через прямое сравнение ценового эффекта и масштаба
        left, right = paths["B"], paths["H"]
        with localcontext() as ctx:
            ctx.prec = 64
            scale = D(0)
            for i in range(2, len(left)):
                e, f = left[i - 1]["equity_usd"], right[i - 1]["equity_usd"]
                p, q = left[i]["price_change_usd"], right[i]["price_change_usd"]
                scale += (e - f) * (p / e + q / f) / 2
            self.assertEqual(format(D("4408.83") - scale, ".12f"), full["effects"]["basket_usd"])

    def test_grouping_can_reverse_dominance(self):
        a = path("B", 120, 60, 6)
        b = path("H", 100, 25, 1)
        with patch.object(feed, "paths", side_effect=AssertionError):
            result = api.split(a, b)
        self.assertEqual(D(result["change_usd"]), 5)
        self.assertEqual(D(result["initial_gap_usd"]), 20)
        self.assertEqual(D(result["capital_shift_usd"]), D("0.075"))
        self.assertEqual(D(result["margin_usd"]), D("0.1"))
        self.assertEqual(D(result["alternate_margin_usd"]), D("-0.05"))
        self.assertIs(result["dominant"], True)
        self.assertIs(result["alternate_dominant"], False)

    def test_zero_base_and_cancelled_unknowns(self):
        a = path("B", 100, 0, 0)
        b = path("H", 100, 20, 1)
        part = api.split(a, b)
        self.assertEqual(part["status"], "UNKNOWN")
        self.assertEqual(D(part["effects"]["unresolved_usd"]), -1)
        self.assertIsNone(part["dominant"])
        for rows, amount in ((a, D(0)), (b, D(-1))):
            rows.append(dict(rows[0], date="2020-01-06", price_change_usd=amount,
                             earned_usd=D(0), fee_usd=D(0)))
        both = api.split(a, b)
        self.assertEqual(D(both["alternate"]["unresolved_usd"]), 0)
        self.assertEqual(both["unresolved_days"], 2)
        self.assertIsNone(both["alternate_dominant"])

    def test_strict_margin_and_stop(self):
        b = path("H", 100, 30, 3)
        tie = api.split(path("B", 100, 60, 12), b)
        self.assertIs(tie["dominant"], False)
        a = path("B", 100, 60, "12.00000000000001")
        close = api.split(a, b)
        self.assertEqual(close["margin_usd"], tie["margin_usd"])
        self.assertIs(close["dominant"], True)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.split(a, b[:1])
        a[1]["nav_usd"] += D("0.000001")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.split(a, b)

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
