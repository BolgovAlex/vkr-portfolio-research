"""Авторские проверки границы и порядка доступа к исходам"""

from copy import deepcopy
from fractions import Fraction as Q
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r187 import feed
from r187.results.astra import api


def sample(key, side, mid, *prices) -> dict:
    levels = dict(zip(feed.OFFSETS, map(Q, prices), strict=True))
    return dict(signal_id=key, symbol=key, side=side, signal_ns=0,
                mid_usd=Q(mid), best_usd=levels[0], limits=levels)


class Guard(unittest.TestCase):
    def test_limit_cost_on_all_signals(self):
        signals = feed.signals()
        original = deepcopy(signals)
        with patch.object(feed, "tasks", side_effect=AssertionError):
            plans = [api.guard(s) for s in signals]
        self.assertEqual(signals, original)
        self.assertEqual(len(plans), 72)
        self.assertEqual(sum(p["chosen_offset"] == 0 for p in plans), 72)
        for s, p in zip(signals, plans, strict=True):
            # Сверка в долларах на одну акцию без обращения формулы границы
            d = 1 if s["side"] == "BUY" else -1
            mid = s["mid_usd"]

            def safe(v):
                return d * (v - mid) + 3 * v / 10000 <= mid / 1000

            self.assertEqual(p["safe_offsets"], [b for b, v in s["limits"].items() if safe(v)])
            tick = Q(p["tick_usd"])
            self.assertEqual((tick * 100).denominator, 1)
            self.assertTrue(safe(tick))
            self.assertFalse(safe(tick + Q(d, 100)))

    def test_equal_limit_and_tie(self):
        for s in (
            sample("X", "BUY", "100.03", "100.04", "100.10", "100.10"),
            sample("Y", "SELL", "99.97", "99.96", "99.90", "99.90"),
        ):
            g = api.guard(s)
            self.assertEqual(Q(g["cap_usd"]), s["limits"][10])
            self.assertEqual(g["cap_usd"], g["tick_usd"])
            self.assertEqual(g["safe_offsets"], [0, 10, 100])
            self.assertEqual(g["chosen_offset"], 10)

    def test_decisions_precede_outcomes(self):
        # Вымышленные строки отделяют отсутствие лимита от неясной глубины
        signals = [
            sample("X", "BUY", "100", "100.07", "100.17", "101.07"),
            sample("Y", "BUY", "100", "100.01", "100.11", "101.01"),
        ]
        self.assertIsNone(api.guard(signals[0])["chosen_offset"])

        def tasks():
            self.assertEqual(decide.call_count, len(signals))
            examples = []
            for s in signals:
                visible = s["symbol"] == "Y"
                for n in feed.SIZES:
                    orders = {}
                    for b in feed.OFFSETS:
                        orders[b] = [
                            dict(case_id=f"{s['symbol']}-{n}-{b}-{delay}", shares=n,
                                 symbol=s["symbol"], side=s["side"], signal_ns=0,
                                 arrival_ns=delay * 1000000, delay_ms=delay, offset_bp=b,
                                 signal_mid_usd=Q(100), vwap_usd=Q(100), total_bps_signal=Q(3),
                                 q_lo=1 if visible else n, q_hi=n,
                                 status="UNKNOWN" if visible else "FULL",
                                 scope="VISIBLE_ONLY" if visible else "COMPLETE")
                            for delay in feed.DELAYS
                        ]
                    examples.append(dict(task_id=f"{s['symbol']}-{n}", signal=s, shares=n, orders=orders))
            return examples

        with (
            patch.object(feed, "signals", return_value=signals),
            patch.object(api, "guard", wraps=api.guard) as decide,
            patch.object(feed, "tasks", side_effect=tasks) as outcomes,
        ):
            result = api.study()
            outcomes.assert_called_once()
            self.assertEqual(decide.call_count, len(signals))
        self.assertEqual(result["all"]["guarded"], {"PASS": 0, "FAIL": 0, "UNKNOWN": 4, "NO_LIMIT": 4})
        self.assertEqual(result["all"]["retrospective"], {"PASS": 4, "FAIL": 0, "UNKNOWN": 4})
        self.assertEqual(result["signals"]["naive_chosen_changes"], 1)

    def test_published_balance(self):
        # Несколько сверок одного прохода без повторной загрузки исходов
        path = Path(__file__).with_name("output") / "summary.json"
        report = json.loads(path.read_text(encoding="utf-8"))["result"]
        total = report["all"]
        self.assertEqual(total["guarded_pass"], {"count": 182, "base": 288, "share": "91/144"})
        self.assertEqual(total["tasks"] - total["partial_without_reject"] - total["any_reject"], 182)
        self.assertEqual(total["retrospective_by_guarded"]["PASS"]["FAIL"], 45)
        self.assertEqual(total["retrospective"], {"PASS": 227, "FAIL": 34, "UNKNOWN": 27})
        self.assertEqual([x["guarded"]["PASS"] for x in report["by_size"].values()], [63, 46, 44, 29])
        self.assertEqual(sum(x["confirmed_gap"]["count"] for x in report["by_size"].values()), 45)
        for status, n in total["fills"].items():
            self.assertEqual(sum(d[status] for d in report["by_delay_ms"].values()), n)
        self.assertEqual(report["signals"]["naive_tick_changes"], 2)

    def test_stop(self):
        s = sample("X", "BUY", "100", "100.01", "100.11", "101.01")
        del s["limits"][10]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.guard(s)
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
