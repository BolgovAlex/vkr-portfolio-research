"""Регрессии на синтетических входах. Исторический стакан не требуется"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare as p

PS = 10**12
SEC = p.NS
DUMMY = [9999999999, 0, -9999999999, 0]


def message(time, kind=1, price=1000100):
    return f"{time},{kind},0,0,{price},-1".encode()


def book(ask=1000100, bid=999900):
    return ",".join(map(str, [ask,100,bid,50,1000300,150,999700,150]+DUMMY*8)).encode()


class Packet(unittest.TestCase):
    def test_strict_cut_and_equal_times(self):
        times = ["9.999999999999", "9.999999999999", "10.0", "10.000000000001"]
        books = [book(), book(1000200), book(), book(1000250)]
        result = p.select(list(map(message, times)), books, [10*SEC])[1][10*SEC]
        self.assertEqual((result["age_ps"], result["row"], result["asks"][0]), (1, 2, [1000200,100]))

    def test_future(self):
        events = [message(1),message(3)]
        self.assertEqual(p.select(events,[book(),book()],[2*SEC]),
                         p.select(events,[book(),book(1000200)],[2*SEC]))

    def test_halt(self):
        events = [message(1,7,-1),message(3,7,0),message(5,7,1),message(7)]
        rows = p.select(events,[book()]*4,[2*SEC,4*SEC,6*SEC])[1]
        self.assertEqual([x["reason"] for x in rows.values()], ["HALTED","HALTED",""])

    def test_age(self):
        self.assertEqual(p.snapshot(61*SEC,(1,PS,False,book()))["status"],"OK")
        self.assertEqual(p.snapshot(61*SEC,(1,PS-1,False,book()))["reason"],"STALE")

    def test_unknown(self):
        for row in (None,(1,PS,False,book(999900)),(1,PS,False,book(999850)),
                    (1,PS,False,",".join(map(str,DUMMY*10)).encode())):
            snap = p.snapshot(2*SEC,row)
            self.assertEqual(snap["status"],"UNKNOWN")
            self.assertEqual(p.limit_price(snap,"BUY",10),"")

    def test_cents(self):
        snap = p.snapshot(2*SEC,(1,PS,False,book()))
        self.assertEqual(p.limit_price(snap,"BUY",10),1001100)
        self.assertEqual(p.limit_price(snap,"SELL",10),999000)
        self.assertEqual(len(snap["asks"]),2)
        self.assertEqual(snap["bids"][0],[999900,50])

    def test_grid(self):
        state = p.snapshot(2*SEC,(1,PS,False,book()))
        cases = list(p.queue("T",{s*SEC:state for s in p.SIGNALS}))
        self.assertEqual(len({r["case_id"] for r in cases}),864)
        self.assertEqual(len({(r["order_id"],r["limit_1e4"]) for r in cases}),288)
        self.assertEqual(max(r["arrival_ns"] for r in cases),55801*SEC)

    def test_stop(self):
        one, two = message(1),message(2)
        for events, rows in [([one,two],[book()]),([two,one],[book(),book()]),
                             ([one],[book()]),([one,two],[book(1000300),book()]),
                             ([message(1,7,5),two],[book(),book()]),([one,two],[b"1,2",book()])]:
            with self.assertRaises(ValueError):
                p.select(events, rows, [2*SEC])

    def test_bad_cache(self):
        source = dict(symbol="X",bytes=3,sha256=p.digest(b"abc"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/"X.zip").write_bytes(b"abd")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                p.archive(source,Path(tmp),False)

    def test_source_pins(self):
        self.assertEqual(tuple(p.registry()),p.SYMBOLS)
        self.assertEqual(p.digest((p.HERE/"kit.csv").read_bytes()),"88576ce9691d83f194c545c77fa07a223f50172e2daa9a42eb438ffa25e8707b")


if __name__ == "__main__":
    unittest.main()
