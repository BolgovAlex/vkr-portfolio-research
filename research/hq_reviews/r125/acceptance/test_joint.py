"""Испытания времени, отсутствия в составе и учета условий на старую акцию"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import outcomes as o

pairs = o.pairs
tape = pairs.tape


class TestPair(unittest.TestCase):
    def setUp(self):
        self.row = {
            "ticker": "TEST",
            "start": "1991-11-29",
            "end": "1991-12-31",
            "start_seen": True,
            "end_status": "SEEN",
            "left": "wiki",
            "right": "wiki",
            "crossing": False,
            "factor": 1.0,
            "sessions": 21,
            "endpoint": 0.2,
        }

    def evaluate(self, **changes):
        row = self.row | changes
        return o.evaluate(row["start"], row["end"], [row], [])

    def test_isolation(self):
        block = self.evaluate()
        self.assertEqual(block["snapshot"]["TEST"]["value"], 0.0)
        self.assertEqual(block["s03"]["TEST"]["value"], 0.2)
        alt = self.evaluate(factor=None, left="EXCLUDED")
        self.assertIsNone(alt["snapshot"]["TEST"]["value"])
        self.assertEqual(alt["s03"], block["s03"])
        other = self.evaluate(sessions=20)
        self.assertEqual(other["snapshot"], block["snapshot"])
        self.assertIsNone(other["s03"]["TEST"]["value"])

    def test_readable_reasons(self):
        item = self.evaluate(factor=None, left="EXCLUDED", sessions=22)
        point = {
            "start": item["start"],
            "end": item["end"],
            "status": "PRESENT",
            "sessions": 22,
            "snapshot": item["snapshot"]["TEST"],
            "s03": item["s03"]["TEST"],
            "exit_or_event": None,
        }
        lines = list(
            o.describe(
                {
                    "asof": pairs.FIRST,
                    "ticker": "TEST",
                    "members": ["TEST"],
                    "current": True,
                    "history": [point],
                    "outside": 0,
                    "known": {"snapshot": 0, "s03": 0},
                }
            )
        )
        self.assertIn(
            "[1] в начале источник вне допуска, в конце есть цена (PRICE_LEFT_EXCLUDED_RIGHT_OK)",
            lines,
        )
        self.assertIn(
            "[2] интервал отличается от 21 сессии XNYS (NOT_21_SESSIONS)", lines
        )
        self.assertRegex(lines[-2], r"22\s+UNKNOWN\[1\]\s+UNKNOWN\[2\]")

    def test_conflict(self):
        with self.assertRaises(ValueError):
            self.evaluate(crossing=True, factor=None)
        with self.assertRaises(ValueError):
            self.evaluate(left="EXCLUDED")
        with self.assertRaises(ValueError):
            o.evaluate(self.row["start"], self.row["end"], [self.row] * 2, [])

    def test_left(self):
        block = self.evaluate(factor=None, end_status="OUTSIDE", endpoint=None)
        self.assertTrue(block["queue"]["TEST"]["left_index"])
        self.assertIsNone(block["snapshot"]["TEST"]["value"])
        self.assertIsNone(block["s03"]["TEST"]["value"])

    def test_drop_interval(self):
        days = tape.dates(pairs.FIRST)
        with self.assertRaises(ValueError):
            o.trail(pairs.FIRST, days, {s: {} for s in days[-61:-2]}, "TEST")
        with self.assertRaises(ValueError):
            o.trail(pairs.FIRST, days, {s: {} for s in days[-61:-1]}, "TEST")


@unittest.skipUnless(os.environ.get("R125_PAIRS"), "Нужна готовая локальная лента")
class TestArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["R125_PAIRS"])
        cls.first = o.query(pairs.FIRST, "AAPL", cls.root)

    def test_actual(self):
        result = self.first
        self.assertEqual(len(result["members"]), 500)
        self.assertEqual(len(result["history"]), 60)
        first, second, third = result["history"][:3]
        self.assertEqual(first["s03"]["value"], 0.11083743842364546)
        self.assertIsNone(first["snapshot"]["value"])
        self.assertEqual([second["sessions"], third["sessions"]], [22, 19])
        for r in (second, third):
            self.assertIsNone(r["s03"]["value"])
        self.assertEqual(result["known"], {"snapshot": 22, "s03": 18})
        self.assertEqual(result["history"][-1]["end"], "1996-11-29")
        self.assertEqual(result["trading"], "STOP")

    def test_boundary(self):
        for day in ("1996-11-29", "2021-12-31", "2000-02-28"):
            with self.assertRaises(ValueError):
                o.query(day, "AAPL", self.root)

        def includes(decision):
            return "1995-01-31" in {
                r["start"] for r in o.query(decision, "AAPL", self.root)["history"]
            }

        self.assertTrue(includes(pairs.FIRST))
        self.assertTrue(includes("2000-02-29"))
        self.assertFalse(includes("2000-03-31"))

    def test_membership(self):
        _, items, table = next(o.windows(pairs.FIRST, self.root))
        self.assertIn("TEN-202211", table)
        self.assertNotIn("TEN-199612", table)
        self.assertIn("TEN-199612", items[-1]["rows"])
        self.assertNotIn("TEN-202211", items[-1]["rows"])
        self.assertEqual(table["TEN-202211"][-1], o.OUTSIDE)

    def test_exchange(self):
        symbol = "CBE-201211"

        def states(day):
            return list(
                o.query(day, symbol, self.root)["last_states_in_window"].values()
            )

        self.assertFalse(states("2012-11-30"))
        (pending,) = states("2012-12-31")
        self.assertEqual(pending["state"], "PENDING")
        (final,) = states("2013-01-31")
        self.assertEqual(pending["event_id"], final["event_id"])
        self.assertEqual(
            (final["cash_claim"], final["free_cash_delta"]), ("783/20", "0")
        )

    def test_truncate(self):
        def restrict(source, name, last):
            idx = name + ".csv"
            shutil.copyfile(source / idx, root / idx)
            (block,) = (row for row in tape.read(root / idx) if row["day"] == last)
            binary = name + ".gz"
            with (source / binary).open("rb") as src:
                (root / binary).write_bytes(
                    src.read(int(block["start"]) + int(block["size"]))
                )

        with tempfile.TemporaryDirectory() as where:
            root = Path(where)
            restrict(self.root, "pairs", "1996-10-31")
            restrict(tape.SHARED, "market", pairs.FIRST)
            reader = tape.months
            with patch.object(tape, "months", lambda days: reader(days, root)):
                self.assertEqual(o.query(pairs.FIRST, "AAPL", root), self.first)
                with (root / "pairs.gz").open("r+b") as out:
                    out.seek(-1, 2)
                    out.truncate()
                with self.assertRaisesRegex(ValueError, "1996-10-31"):
                    o.query(pairs.FIRST, "AAPL", root)
                with (root / "pairs.csv").open("ab") as out:
                    out.write(b"\n")
                with self.assertRaisesRegex(ValueError, "индекс"):
                    o.query(pairs.FIRST, "AAPL", root)
