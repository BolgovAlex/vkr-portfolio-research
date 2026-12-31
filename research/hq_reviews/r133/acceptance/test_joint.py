import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from joint import app, feed

ROOT = os.environ.get("R133_DATA")


class Public(unittest.TestCase):
    def test_calendar(self):
        for f in ("signals", "after"):
            data = [
                json.loads(line)
                for line in (app.OUTPUT / (f + ".jsonl")).read_text().splitlines()
            ]
            self.assertEqual(len(data), 1200)
            for row, (day, k) in zip(
                data, joint.product(feed.DAYS, feed.BOOKS), strict=True
            ):
                self.assertEqual((row["day"], row["book"]), (day, k))
                self.assertNotIn('"private"', app.encode(row))
                self.assertNotIn('"positions"', app.encode(row))

    def test_aggregate(self):
        j = app.history(None)
        joint.validate_history(j)
        self.assertIn("0/25", app.history_text(j))
        j["strict"]["books"]["M"]["nav_usd"] -= 1
        with self.assertRaises(ValueError):
            joint.validate_history(j)

    def test_cash_exit(self):
        r = app.public_date("2000-01-31", "H", False)
        self.assertNotIn("after", r)
        self.assertFalse(r["decision"]["ready"])
        self.assertGreater(r["trades_in_weights"]["sells"], 0)

    def test_missed_return(self):
        r = app.public_date("2019-06-28", "H", True)
        self.assertEqual(r["prior"], "STRICT")
        self.assertEqual(r["after"]["phase"], "FLAT")
        self.assertTrue(r["after"]["substitution"])
        self.assertEqual(app.public_date("2019-07-31", "H", False)["prior"], "FLAT")

    def test_price_rights_and_edge(self):
        def entry(d, k="H"):
            return app.public_date(d, k, True)["after"]["independent_entry"]

        self.assertEqual(entry(feed.FIRST)["status"], "NO_NOMINAL_COVERAGE")
        self.assertEqual(entry(feed.LATE)["missing"], 2)
        self.assertEqual(entry("2012-12-31")["claims"]["unknown"], 2)
        m = entry("2017-08-31", "M")
        self.assertEqual((m["positive"], m["claims"]["pending"]), (8, 5))
        self.assertIsNone(entry(feed.LAST)["claims"]["shared"])

    def test_bad_request(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(app.main(["date", "2000-02-01", "B"]), 2)
            self.assertEqual(app.main(["date", "2021-12-31", "M"]), 2)
            with self.assertRaises(SystemExit):
                app.main(["date", feed.FIRST, "H", "--details"])

    def test_demo(self):
        self.assertEqual(app.example()["scope"], "SYNTHETIC_ONLY")


@unittest.skipUnless(ROOT, "Требуется пакет R132")
class Local(unittest.TestCase):
    def test_no_future(self):
        with (
            patch.object(feed, "outcomes", side_effect=AssertionError),
            patch.object(feed, "cuts", side_effect=AssertionError),
        ):
            r = app.replay_date(Path(ROOT), feed.FIRST, "H", False, False)
            self.assertEqual(r, app.public_date(feed.FIRST, "H", False))
        day = "2017-08-31"
        seen = []
        reader = feed.outcomes

        def past(root, **options):
            self.assertLessEqual(options["through"], day)
            seen.append(options["through"])
            return reader(root, **options)

        with (
            patch.object(feed, "outcomes", past),
            patch.object(feed, "cuts", side_effect=AssertionError),
        ):
            self.assertEqual(
                app.replay_date(Path(ROOT), day, "M", False, False),
                app.public_date(day, "M", False),
            )
        self.assertEqual(seen, [day])

    def test_locally(self):
        for d, k in [
            (feed.LATE, "H"),
            ("2012-12-31", "H"),
            ("2017-08-31", "M"),
            (feed.LAST, "E"),
        ]:
            row = app.replay_date(Path(ROOT), d, k, True, True)
            app.encode(row)
            self.assertIn("selection", row.pop("private"))
            self.assertIn("purchase", row["after"].pop("private"))
            self.assertEqual(row, app.public_date(d, k, True))

    def test_no_fallback(self):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            self.assertEqual(
                app.main(["history", "--data", str(app.OUTPUT / "missing")]), 2
            )
            self.assertEqual(out.getvalue(), "")

    def test_whole_replay(self):
        self.assertEqual(app.history(Path(ROOT)), app.history(None))


if __name__ == "__main__":
    unittest.main()
