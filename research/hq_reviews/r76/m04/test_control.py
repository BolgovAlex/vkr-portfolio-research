"""Допуск и разделение входов на искусственных метках. Без команд и счетов"""
from datetime import timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import controller
import frames
import permission as p
from frames_common import whole
from trajectory import identity


class Limits(unittest.TestCase):
    def test_not_granted(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            with (patch.object(p,"GRANT",folder/"absent.json"),
                  patch.object(p.timing,"now",return_value=p.timing.LIMIT-timedelta(hours=3)),
                  patch.object(p,"git",side_effect=AssertionError),
                  self.assertRaisesRegex(ValueError,"NOT_GRANTED")):
                p.start_once(folder/"output")
            self.assertFalse(any(folder.iterdir()))

    def test_after_limit(self):
        with tempfile.TemporaryDirectory() as d:
            with (patch.object(p.timing,"now",return_value=p.timing.LIMIT-timedelta(seconds=7199)),
                  patch.object(p,"git",side_effect=AssertionError),
                  self.assertRaisesRegex(ValueError,"START_WINDOW")):
                p.start_once(Path(d).resolve()/"output")

    def test_missing_terms(self):
        with (patch.object(p,"digest",return_value="0"*64),
              self.assertRaisesRegex(ValueError,"TERMS")):
            p.validate(dict(status="GRANTED",independent_review="synthetic",single_use="0"*64),"0"*40)

    def test_identity(self):
        self.assertEqual([identity(m,w) for w in range(1,13) for m in "HBM"],list(range(1,37)))
        groups = list(controller.groups(controller.CALENDAR.read_bytes()))
        self.assertEqual(len(groups),18)
        for (_,stage,model),rows in groups:
            self.assertEqual([identity(model,int(r["window"])) for r in rows],
                             [identity(model,i) for i in range(1,3 if stage=="prefix" else 13)])

    def test_units(self):
        self.assertEqual(whole("1.10",100),110)
        self.assertEqual(whole("0.001",1000000),1000)
        for bad in ["0","-1","1.001"]:
            with self.assertRaisesRegex(ValueError,"USD_UNIT"):
                whole(bad,100)

    def test_mixed_dates(self):
        a,b = "2019-12-31","2020-01-02"
        with self.assertRaisesRegex(ValueError,"LATE_SOURCE"):
            frames.clipped({a:[{"signal":a},{"signal":b}]},a,lambda k:True)

    def test_frames(self):
        a,b,c = "2019-12-31","2020-01-02","2020-01-03"
        f = object.__new__(frames.Tape)
        f.days,f.mode,f.grid,f.splits = [b,c],"1",{a:([b,c],{})},{a:[b,c]}
        f.src = {k:{a:[dict(signal=a)],c:[dict(signal=c)]}
                 for k in ("marks","intervals","forecasts","universe")}
        f.daily = {k:{(a,d):[dict(date=d)] for d in (b,c)}
                   for k in ("events","coverage","closes","execution")}
        f.settle = {b:[dict(release=c)],c:[dict(release="later")]}
        f.factors = {a:"1",b:"2",c:"3"}
        f.pairs = {(a,c):dict(date=c)}
        f.prices = {(a,d):{("signal" if d==a else "close","SYNTHETIC_01"):dict(date=d)}
                    for d in (a,b,c)}
        start,scale,cur,offer = f.frame(a,a)
        self.assertEqual((scale,offer),(("1","1"),None))
        self.assertEqual(start.src.forecasts,{a:[dict(signal=a)]})
        self.assertEqual(start.closes, {})
        self.assertEqual(start.settle, {})
        start.src.marks[a].clear()
        self.assertTrue(f.src["marks"][a])
        day,scale,cur,offer = f.frame(a,b)
        self.assertEqual((scale,offer),(("1","2"),None))
        self.assertEqual(day.src.forecasts,{})
        self.assertEqual(day.src.marks,{})
        self.assertEqual(day.events,{(a,b):[dict(date=b)]})
        self.assertEqual(day.settle,{b:[dict(release=c)]})
        self.assertEqual(list(cur.values()),[dict(date=b)])
        with self.assertRaisesRegex(ValueError,"OUT_OF_SCOPE"):
            f.frame(a,"2020-01-31")


if __name__=="__main__":
    unittest.main()
