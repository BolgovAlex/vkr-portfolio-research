"""Контроль передачи фактических выходов программ на фиксированном примере"""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import accept as a


def change(path, adjust):
    rows = a.read(path)
    adjust(rows)
    path.unlink()
    a.write(path,rows)


class Integrated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        area = tempfile.TemporaryDirectory()
        cls.addClassCleanup(area.cleanup)
        cls.work = Path(area.name)
        cls.report = a.assemble(cls.work)

    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)

    def test_digest(self):
        for f in self.report.iterdir():
            self.assertEqual(a.sha(f), a.sha(a.HERE/f.name), f.name)

    def test_handoffs(self):
        for cut in ("prefix","full"):
            f = self.work/cut
            for src,dst in (("terra_a/fills","terra_b-in/fills"),("terra_a/fills","sol_2-in/fills"),
                            ("terra_a/expected_cost","sol_2-in/expected_cost"),
                            ("terra_b/events","sol_2-in/events")):
                self.assertEqual(a.sha(f/(src+".csv")),a.sha(f/(dst+".csv")))
        self.assertEqual(a.sha(self.work/"prefix/sol_2/holdings.csv"),
                         a.sha(self.work/"full/terra_a-in/holdings.csv"))

    def test_cut(self):
        early = self.work/"prefix"
        for role in ("terra_a","terra_b"):
            self.assertFalse((early/(role+"-in")/"market"/a.prev.JAN).exists())
        for name, field in (("calendar","date"),("orders","execution"),("packets","execution"),
                            ("fills","execution"),("expected_cost","execution"),("events","date"),("closes","date")):
            self.assertTrue(all(r[field] <= a.prev.JAN for r in a.read(early/"sol_2-in"/(name+".csv"))))

    def test_zero_payment(self):
        f = self.root/"full"
        shutil.copytree(self.work/"full",f)
        def remove_zero(rows):
            rows.remove(next(r for r in rows if r["date"]==a.prev.END and r["amount_usd"]=="0"))
        change(f/"terra_b/events.csv",remove_zero)
        with self.assertRaisesRegex(ValueError,"events.*keys"):
            a.verify_window(f,a.prev.END)

    def test_lost_everywhere(self):
        f = self.root/"full"
        shutil.copytree(self.work/"full",f)
        names = ("terra_a-in/orders.csv","terra_a/fills.csv","terra_a/expected_cost.csv")
        first = next(iter(a.index(a.read(f/names[0]),a.TRADE)))
        for name in names:
            def drop(rows):
                rows.remove(a.index(rows,a.TRADE)[first])
            change(f/name,drop)
        with self.assertRaisesRegex(ValueError,"order commitment"):
            a.verify_trades(f)
        groups = a.read(f/"terra_a-in/packets.csv")
        altered = a.packets.seal(groups,a.read(f/names[0]))
        change(f/"terra_a-in/packets.csv",lambda rows: rows.__setitem__(slice(None),altered))
        with self.assertRaisesRegex(ValueError,"manifest"):
            a.verify_trades(f)

    def test_wrong_fee(self):
        f = self.root/"prefix"
        shutil.copytree(self.work/"prefix",f)
        change(f/"terra_a/expected_cost.csv",lambda rows: rows[0].update(commission_usd="0"))
        with self.assertRaisesRegex(ValueError,"fee"):
            a.verify_trades(f)

    def test_payment_phase(self):
        f = self.root/"full"
        shutil.copytree(self.work/"full",f)
        def alter(rows):
            row = next(r for r in rows if r["model"]=="H" and r["execution"]==a.prev.END
                       and r["phase"]=="execution")
            row["remaining_usd"] = "1387.115256"
        change(f/"sol_2/packet_checks.csv",alter)
        with self.assertRaisesRegex(ValueError,"remaining"):
            a.cash_phases(f)

    def test_unavailable_evidence(self):
        folder = self.work/"astra/H_2020-01-31"
        corrupt = self.root/"proof"
        shutil.copytree(a.ROLES/"astra/first"/folder.name,corrupt)
        (corrupt/"proof.json").unlink()
        with self.assertRaisesRegex(ValueError,"UNKNOWN"):
            a.call(a.ROLES/"astra/verify.py",folder,corrupt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
