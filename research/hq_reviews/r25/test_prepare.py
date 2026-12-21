"""Проверка календаря, переноса выпусков и отсутствия влияния будущего на состав"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import prepare as p


class Tests(unittest.TestCase):
    def setUp(self):
        self.days = p.rows(p.ROOT/p.CAL)
        self.sessions,self.signals = p.timeline(self.days)
        self.tape = {day:{"ids":[f"X{i}" for i in range(16)]} for day in self.signals}

    def test_calendar_hole(self):
        for day in ("2020-01-02","2020-01-04"):
            with self.assertRaisesRegex(ValueError,"calendar"):
                p.timeline([r for r in self.days if r["date"]!=day])

    def test_order(self):
        day = self.signals[2]
        changed = {**self.tape,day:{"ids":self.tape[day]["ids"][::-1]}}
        with self.assertRaisesRegex(ValueError,"ids"):
            p.grid(self.sessions,self.signals,self.tape,changed)

    def test_carry(self):
        day = self.signals[7]
        later = self.signals[8]
        base = p.grid(self.sessions,self.signals,self.tape,self.tape)[1]
        self.tape[day]["ids"][0] = "Y"
        new = p.grid(self.sessions,self.signals,self.tape,self.tape)[1]
        self.assertEqual([r for r in base if r["signal"]<day],[r for r in new if r["signal"]<day])
        status = {(r["signal"],r["security_id"]):r["active"] for r in new}
        self.assertEqual([status[d,s] for d in (day,later) for s in ("Y","X0")],[1,0,0,1])


if __name__=="__main__":
    unittest.main()
