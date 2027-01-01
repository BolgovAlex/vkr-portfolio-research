from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r185 import feed
from r185.acceptance import report
from r184.acceptance import app as engine


def run(*args, ok=True):
    res = subprocess.run(
        [sys.executable, "-ISB", HERE.parents[3] / "tools/portfolio.py", *args],
        capture_output=True,
        encoding="utf-8",
    )
    if (res.returncode == 0) != ok:
        raise AssertionError(res.stderr[:150])
    return res


class TestReport(unittest.TestCase):
    def test_program(self):
        with TemporaryDirectory() as work:
            folder = Path(work) / "example"
            run("demo", folder)
            self.assertEqual(
                (folder / "report.html").read_text(encoding="utf-8"),
                report.html(feed.closed("B", "full")),
            )
            self.assertEqual(
                engine.resume(folder / "second")["book"]["cash"], 138164508
            )
            first = Path(work) / "manual"
            run(
                "plan",
                first,
                "--model",
                "H",
                "--cash-usd",
                "999.000001",
                "--position",
                "TEST_A=2",
                "--claim",
                "71/D/TEST_B=0.07",
            )
            state = engine.resume(first)
            self.assertEqual(report.collect(state)["account"]["nav"], 1019070001)
            bad = Path(work) / "bad"
            run(
                "plan",
                bad,
                "--model",
                "B",
                "--cash-usd",
                "8",
                "--position",
                "TEST_A=2",
                "--position",
                "TEST_A=1",
                ok=False,
            )
            self.assertFalse(bad.exists())

    def test_stage(self):
        s = feed.sold("H", "half")
        with (
            patch.object(feed, "closed", side_effect=AssertionError),
            patch.object(feed.source, "closing", side_effect=AssertionError),
        ):
            data = report.collect(s)
            self.assertIsNone(data["cost"])
            self.assertIsNone(data["limits"]["close"])
            page = report.html(s)
        self.assertIn("-0,0012997", page)
        self.assertIn("0,02 USD", page)
        self.assertNotIn("1000,862003", page)

    def test_denominators(self):
        full = report.costs(report.collect(feed.closed("B", "full"))["cost"])
        self.assertIn("<td>Проскальзывание</td><td>0,510000</td><td>5,1000</td>", full)
        self.assertIn("обороту - 6,6126 б.п.", full)
        none = report.costs(report.collect(feed.closed("H", "none"))["cost"])
        self.assertIn("<td>Проскальзывание</td><td>0,000000</td><td>0,0000</td>", none)
        self.assertIn("не определено при нулевом обороте", none)

    def test_cost(self):
        full = report.collect(feed.closed("B", "full"))
        self.assertEqual(full["selection"]["methods"]["B"]["negative_value"], 173500000)
        self.assertEqual(full["cost"]["gap"], 741456)
        none = report.collect(feed.closed("H", "none"))
        self.assertIsNone(none["cost"]["slippage_bp"])
        self.assertEqual(none["cost"]["gap"], -5070000)


if __name__ == "__main__":
    unittest.main()
