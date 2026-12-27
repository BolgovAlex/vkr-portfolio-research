"""Вымышленные часы, команды принятия решений не создаются"""
import unittest
from datetime import timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from timing import begin, LIMIT, Expired, NANO
from sequence import Ledger, groups, calendar, key, CALENDAR


class Simulated:
    def __init__(self):
        self.wall = LIMIT-timedelta(hours=2)
        self.ticks = 17

    def begin(self):
        return begin(lambda:self.wall, lambda:self.ticks)

    def advance(self, seconds):
        self.wall += timedelta(seconds=seconds)
        self.ticks += int(seconds*NANO)


class Checks(unittest.TestCase):
    def test_latest_start(self):
        t = Simulated()
        self.assertEqual(t.begin().seconds(),6000)
        t.advance(0.000001)
        with self.assertRaises(Expired):
            t.begin()
        t.wall = LIMIT.replace(tzinfo=timezone(timedelta(hours=3)))
        with self.assertRaises(Expired):
            t.begin()

    def test_at_deadline(self):
        for stop in ("ticks", "wall", "both"):
            t = Simulated()
            c = t.begin()
            if stop in ("ticks", "both"):
                t.ticks += 6000*NANO
            if stop in ("wall", "both"):
                t.wall += timedelta(minutes=100)
            with self.assertRaises(Expired):
                c.seconds()

    def test_budget(self):
        t = Simulated()
        c = t.begin()
        self.assertLessEqual(c.command_timeout(),120)
        t.advance(5900)
        self.assertLess(c.command_timeout(),100)
        t.advance(98)
        with self.assertRaises(Expired):
            c.command_timeout()
        self.assertEqual(c.seconds(),2)

    def test_conflict(self):
        for field in ("ticks","wall"):
            t = Simulated()
            c = t.begin()
            t.advance(50)
            c.seconds()
            if field=="ticks":
                t.ticks-=1
            else:
                t.wall-=timedelta(microseconds=1)
            with self.assertRaises(ValueError):
                c.seconds()


class Budget(unittest.TestCase):
    def setUp(self):
        self.raw = CALENDAR.read_bytes()
        self.rows = calendar(self.raw)

    def test_calendar(self):
        self.assertEqual(len(self.rows),126)
        self.assertEqual([len(g) for k,g in groups(self.raw)],[2,2,2,12,12,12]*3)
        self.assertEqual({r["authorization"] for r in self.rows},{"NOT_GRANTED"})
        with self.assertRaises(ValueError):
            calendar(self.raw.replace(b"NOT_GRANTED",b"GRANTED",1))

    def test_all(self):
        book = Ledger()
        for i,row in enumerate(self.rows):
            self.assertEqual(book.reserve(row),i+1)
            book.finish(row,"VERIFIED")
        book.close("DONE")
        counts=book.totals()
        for m in "HBM":
            self.assertEqual(counts["prefix_"+m]["reserved"],6)
            self.assertEqual(counts["year_"+m]["reserved"],36)
        self.assertEqual(sum(v["search_ceiling"] for v in counts.values()),504)
        with self.assertRaises(ValueError):
            book.reserve(self.rows[0])

    def test_local(self):
        for i,row in enumerate(self.rows):
            book = Ledger()
            for item in self.rows:
                if key(item) in book.lost:
                    book.skip()
                    continue
                book.reserve(item)
                book.finish(item, "VERIFIED")
                if item == row:
                    book.abandon_path(key(item), "REQUIRED_EXIT")
            book.close("DONE")
            untouched = [j for j,entry in enumerate(book.entries) if not entry["requested"]]
            expected = [n for n,item in enumerate(self.rows)
                        if (n>i and row["regime"]==item["regime"] and row["model"]==item["model"])]
            self.assertEqual(untouched,expected)

    def test_mutations(self):
        book = Ledger()
        r = self.rows[0]
        for op in (lambda:book.reserve(self.rows[1]),lambda:book.finish(r,"VERIFIED"),
                   lambda:book.abandon_path(key(r),"REQUIRED_EXIT"),
                   lambda:book.abandon_path(key(r),"PROOF_ERROR"),lambda:book.close("DONE")):
            with self.assertRaises(ValueError):
                op()
        book.reserve(r)
        with self.assertRaises(ValueError):
            book.reserve(r)
        with self.assertRaises(ValueError):
            book.close("TIME_STOP")
        book.finish(r,"GLOBAL_STOP")
        self.assertEqual(sum(t["unused"] for t in book.totals().values()),125)
        self.assertTrue(all(t["state"]=="GLOBAL_STOP" for t in book.entries))

    def test_before_unknown(self):
        book = Ledger()
        book.abandon_path(key(self.rows[0]),"DEPENDENT_UNKNOWN")
        self.assertEqual(book.reserve(self.rows[2]),3)
        book.finish(self.rows[2],"VERIFIED")
        book.close("TIME_STOP")
        self.assertFalse(any(t["requested"] for t in book.entries[3:]))
        self.assertEqual(book.entries[0]["state"],"DEPENDENT_UNKNOWN")


if __name__ == "__main__":
    unittest.main()
