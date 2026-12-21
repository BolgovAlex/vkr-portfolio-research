"""Проверка сведения R24, включая смену знака и недопустимые ряды"""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import accept as a


class Audit(unittest.TestCase):
    def damage(self,path,col,value):
        read = a.rows
        def change(src):
            data = read(src)
            if str(src).endswith(path):
                if col=="duplicate":
                    data.append(data[0])
                else:
                    self.assertNotEqual(data[0][col],value)
                    data[0][col]=value
            return data
        with patch.object(a,"rows",change), self.assertRaises((ValueError,KeyError)):
            a.evidence(*a.pools())

    def test_duplicates(self):
        self.damage("astra/witnesses.csv","duplicate","")

    def test_order(self):
        self.damage("astra/witness_fills.csv","filled","1")

    def test_tie(self):
        self.damage("astra/zero.csv","weight_hi","2")

    def test_capacity(self):
        self.damage("astra/witnesses.csv","capacity","0")

    def test_local(self):
        self.damage("sol_1/output/local.csv","upper_bp","7")

    def test_cash(self):
        self.damage("sol_2/output/ledger.csv","closing_cash_usd","0")

    def test_independent(self):
        self.damage("second_attempt/independent.csv","upper_bps","0")

    def test_breakpoints(self):
        group = (-1,a.F(100),a.F(98),dict(H=6,B=11,M=9))
        weights = {"H":a.F(-10,99),"M":a.F(20,201)}
        for mode in a.MODES:
            values = []
            for k in (range(12) if mode=="FREE_CAP" else [11]):
                for t in range(k+1):
                    cost = 0
                    for m,coeff in weights.items():
                        qty = min(k,group[3][m])
                        gross = sum(100 if j<t else 98 for j in range(qty))
                        cost += coeff*(100*qty-gross+a.F(3*gross,10000))
                    values.append(cost)
            self.assertEqual(a.local(group,"LIMIT",mode,weights),(min(values),max(values)))


if __name__=="__main__":
    unittest.main()
