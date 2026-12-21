"""Искусственные подмены для короткого опыта, без поиска"""
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pilot as p


class Tests(unittest.TestCase):
    def test_price(self):
        self.assertEqual(p.reprice("41.710",0),"41.710")
        self.assertEqual(p.reprice("41.71",1),"41.714171")

    def test_missing_and_changed(self):
        with tempfile.TemporaryDirectory() as t:
            left,right = Path(t)/"a",Path(t)/"b"
            left.mkdir()
            right.mkdir()
            (left/"key").write_bytes(b"AB")
            with self.assertRaisesRegex(ValueError,"coverage"):
                p.same(left,right)
            (right/"key").write_bytes(b"BA")
            with self.assertRaisesRegex(ValueError,"mismatch"):
                p.same(left,right)

    def test_booking(self):
        package = dict(model="M",signal=p.FIRST,execution=p.DAYS[p.FIRST])
        item = dict(**package,security_id="X",held_at_signal="0",signed_order="2",
                    signal_mark_usd="1",order_limit_usd="1.05")
        lock = p.packets.seal([package],[item])
        with self.assertRaisesRegex(ValueError,"commitment"):
            p.packets.verify(lock,[],fills=[],expected_cost=[])
        with self.assertRaisesRegex(ValueError,"commitment"):
            p.packets.verify(lock,[dict(item,signed_order="1")])
        with self.assertRaisesRegex(ValueError,"missing"):
            p.packets.verify(lock,[item],fills=[])

    def test_first_state(self):
        balance,held = p.initial(False)
        held[0]["held_shares"] = "1"
        with tempfile.TemporaryDirectory() as t,self.assertRaisesRegex(ValueError,"frozen input"):
            p.decision_input(Path(t)/("H_"+p.FIRST),"H",p.FIRST,balance,held,False,False)

    def test_archive_zero(self):
        with tempfile.TemporaryDirectory() as t:
            p.trip(Path(t)/"archive_zero","preflight",True)


if __name__=="__main__":
    unittest.main()
