from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
import io
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import app


class Examples(unittest.TestCase):
    def test_calendar(self):
        report, rows = app.calculate()
        self.assertEqual(len(rows), 600)
        for g, n, clean in (("HBM", 12, 11), ("HBME", 11, 10)):
            r = report[g]
            self.assertEqual([v["count"] for v in r["history"]], [300, 270, 205])
            self.assertEqual(r["priced_transfer"]["count"], n)
            self.assertEqual(r["omit_one"]["no_zero"]["count"], clean)
            self.assertEqual(r["separate_inputs"]["all"][-1]["count"], 0)
            self.assertIsNone(r["separate_inputs"]["all"][-1]["lost_share"])
        self.assertEqual(
            (report["HBM"]["zero_dates"], report["HBM"]["min_zero"]), (137, 3)
        )
        p = report["HBM"]["purchases"]
        self.assertEqual(
            [sum(r[k] for r in p) for k in ("targets", "positive", "zero")],
            [415, 295, 120],
        )
        self.assertIsNone(rows[0]["joint"])
        self.assertFalse(rows[-1]["joint"])

    def test_signal_view(self):
        out = io.StringIO()
        with (
            patch.object(app.feed, "cases", side_effect=AssertionError),
            patch.object(sys, "argv", ["app", "signal", "2019-06-28", "--json"]),
            redirect_stdout(out),
        ):
            app.main()
        signal = json.loads(out.getvalue())
        self.assertTrue(signal["strict_in"])
        self.assertFalse(
            {"after", "strict_out", "end", "lots", "rights", "substitution"}
            & signal.keys()
        )
        r = next(r for r in app.feed.cases() if r["day"] == signal["day"])
        v = app.month(r, "HBM")
        self.assertEqual(v["signal"], signal)
        self.assertTrue(v["phase"]["first_dependent"])
        self.assertFalse(v["phase"]["strict_out"])

    def test_missing_and_zero(self):
        rows = {r["day"]: r for r in app.feed.cases()}
        r = app.month(rows["2016-05-31"], "HBM")
        self.assertEqual([x["zero"] for x in r["lots"].values()], [4, 0, 2])
        self.assertTrue(r["entry"]["priced"] and r["entry"]["transfer"])
        self.assertTrue(r["rights"]["clear"] and r["rights"]["pending"])
        self.assertFalse(r["entry"]["passed"])
        self.assertFalse(app.month(rows["2010-07-30"], "HBM")["entry"]["priced"])
        self.assertFalse(app.month(rows["2021-11-30"], "HBM")["rights"]["observed"])


if __name__ == "__main__":
    unittest.main()
