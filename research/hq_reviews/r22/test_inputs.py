"""Совместимость форматов R22 и проверка описи без вызова решателей"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import join as j
import packets
import prepare as kit


class Kits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        for role in kit.ROLES:
            j.call(kit.HERE/"prepare.py", role, cls.root/role)

    def test_isolated_inputs(self):
        for role in ("sol_1", "astra"):
            for folder in (self.root/role).iterdir():
                self.assertEqual({f.name for f in folder.iterdir()},
                                 {"state.csv","holdings.csv","marks.csv","forecast.json"})
                model, day = folder.name.split("_")
                for f in ("state.csv", "holdings.csv"):
                    for row in j.read(folder/f):
                        self.assertEqual((row["model"],row["signal"]), (model, day))
                forecast = j.json.loads((folder/"forecast.json").read_text())
                self.assertEqual(forecast["signal"],day)
                self.assertEqual(set(forecast["forecasts"]), {"boosted_market" if model=="B" else "history"})
                self.assertEqual(len(forecast["ids"]),16)
                self.assertEqual(len(forecast["ranks"]),60)
        for day in j.DAYS:
            self.assertEqual((self.root/"sol_1"/("M_"+day)/"forecast.json").read_bytes(),
                             (self.root/"astra"/("H_"+day)/"forecast.json").read_bytes())

    def test_alignment(self):
        for cut, count in (("prefix",30),("full",67)):
            a,b,s = [self.root/role/cut for role in ("terra_a","terra_b","sol_2")]
            for name in ("packets.csv","orders.csv","calendar.csv"):
                self.assertEqual((a/name).read_bytes(),(b/name).read_bytes())
                self.assertEqual((a/name).read_bytes(),(s/name).read_bytes())
            self.assertEqual((b/"fills.csv").read_bytes(),(s/"fills.csv").read_bytes())
            self.assertEqual(len(j.read(a/"orders.csv")),count)
            packets.verify(j.read(a/"packets.csv"), j.read(a/"orders.csv")[::-1],
                           fills=j.read(b/"fills.csv"), fees=j.read(s/"expected_cost.csv"))
        for role in ("terra_a","terra_b"):
            self.assertFalse((self.root/role/"prefix/market"/j.JAN).exists())
        self.assertEqual(len(j.read(self.root/"sol_2/prefix/closes.csv")),336)

    def test_dropped_everywhere(self):
        d = self.root/"sol_2/full"
        omit = lambda f: [r for r in j.read(d/f) if tuple(r[n] for n in j.TRADE) != lost]
        lost = tuple(j.read(d/"orders.csv")[0][n] for n in j.TRADE)
        with self.assertRaisesRegex(ValueError,"order commitment"):
            packets.verify(j.read(d/"packets.csv"),omit("orders.csv"),fills=omit("fills.csv"),
                           fees=omit("expected_cost.csv"))

    def test_duplicate_and_changed_limit(self):
        d = self.root/"terra_a/prefix"
        table, orders = j.read(d/"packets.csv"), j.read(d/"orders.csv")
        with self.assertRaisesRegex(ValueError,"duplicate"):
            packets.verify(table, orders+[orders[0]])
        with self.assertRaisesRegex(ValueError,"order commitment"):
            packets.verify(table, [dict(orders[0],order_limit_usd="1")]+orders[1:])

    def test_empty_book_and_refusal(self):
        a = dict(model="X",signal="2000-01-03",execution="2000-01-04")
        b = dict(a,model="Y")
        key = dict(a,security_id="SYNTH")
        orders = [dict(key,held_at_signal="0",signed_order="2",signal_mark_usd="10",order_limit_usd="10.50")]
        table = packets.seal([a,b], orders)
        self.assertEqual([r["order_count"] for r in table],["1","0"])
        fills = [dict(key,archived_fill="0",fill_price_usd="")]
        packets.verify(table, orders, fills=fills, fees=[dict(key,commission_usd="0")])
        with self.assertRaisesRegex(ValueError,"missing or extra"):
            packets.verify(table, orders, fills=[])
        with self.assertRaisesRegex(ValueError,"duplicate"):
            packets.verify(table, orders, fills=fills*2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
