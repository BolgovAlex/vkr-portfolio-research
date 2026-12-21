"""Локальные проверки сверки R23 на копии входов и результатов"""
from pathlib import Path
import tempfile
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import accept as a


class Audit(unittest.TestCase):
    def test_equivalent(self):
        a.compare({"price":"6.7305"},"same",price=a.F(13461,2000))

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            a.index([{"case_id":"a"}]*2,"case_id")

    def change(self, file, field, value, match=0):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"results"
            shutil.copytree(a.RESULTS,root)
            rows = a.read(root/file)
            self.assertNotEqual(rows[match][field],value)
            rows[match][field] = value
            a.write(root/file,rows)
            with patch.object(a,"RESULTS",root), self.assertRaises(ValueError):
                groups,_ = a.cases(INPUT)
                a.summaries(groups)

    def test_fee(self):
        self.change("terra_b/second_attempt/fills.csv","fee_usd","0")

    def test_time(self):
        self.change("terra_a/coverage.csv","arrival_row","1")

    def test_cost(self):
        self.change("terra_b/second_attempt/costs.csv","movement_usd","1")

    def test_unresolved(self):
        path = "sol_2/output/ledger.csv"
        i = next(i for i,row in enumerate(a.read(a.RESULTS/path)) if row["status"]=="UNKNOWN")
        self.change(path,"final_nav_usd","0",i)

    def test_final(self):
        self.change("sol_2/output/visible_ledger.csv","basis","FINAL")

    def test_cohort(self):
        path = "astra/pairs.csv"
        i = next(i for i,r in enumerate(a.read(a.RESULTS/path)) if
                 r["symbol"]==r["shares"]=="ALL" and r["cohort"]=="three_exact")
        self.change(path,"n","864",i)

    def test_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"input"
            shutil.copytree(INPUT,root)
            with (root/"AMZN/orders.csv").open("ab") as dst:
                dst.write(b"\n")
            with self.assertRaisesRegex(ValueError,"orders.csv"):
                a.inputs(root)


if __name__=="__main__":
    INPUT = Path(sys.argv.pop(1))
    unittest.main()
