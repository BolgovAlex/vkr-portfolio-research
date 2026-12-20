"""Проверки стыков. Никаких исполнений контрольных заявок"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import join as j


def replace(path, values):
    path.unlink()
    j.write(path, values)


class Joined(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.work = Path(scratch.name)
        cls.report = j.assemble(cls.work)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name)

    def part(self, name="prefix"):
        target = self.temp / name
        shutil.copytree(self.work / name, target)
        (target / "bridge.csv").unlink()
        return target

    def test_exact_outputs(self):
        for f in self.report.iterdir():
            self.assertEqual(f.read_bytes(), (j.HERE/f.name).read_bytes(), f.name)

    def test_no_later_observations(self):
        folder = self.work / "prefix"
        for name in ("auction-in", "rights-in"):
            self.assertFalse((folder / name / "market" / j.JAN).exists())
        for name, n in {"calendar":22, "fills":30, "expected_cost":30, "events":21,
                        "marks":38, "closes":336, "planned_dates":5}.items():
            self.assertEqual(len(j.read(folder / "ledger-in" / (name+".csv"))), n)
        self.assertEqual((folder/"plans.csv").read_bytes(), (self.work/"full/plans.csv").read_bytes())

    def test_changed_reserved_cash(self):
        changes = j.read(self.report / "changes.csv")
        self.assertEqual([(r["model"], r["security_id"], r["reserve_delta_usd"]) for r in changes],
                         [("H","CUSIP.337932107","-51.045309"), ("H","CUSIP.704326107","0.000000"),
                          ("H","CUSIP.713448108","0.000000"), ("M","CUSIP.760759100","0.000000")])
        orders = j.index(j.read(self.work/"control/expected_orders.csv"), j.KEY)
        cash = orders["B",j.JAN,"CUSIP.704326107"]
        self.assertEqual([cash[k] for k in ("control_raw_signed","published_control_sent_signed",
                                            "published_control_limit_usd")], ["2","0",""])

    def test_missing_pair(self):
        folder = self.part()
        data = folder/"ledger-in"
        key = next(iter(j.index(j.read(data/"fills.csv"), j.TRADE)))
        for p in (data/"fills.csv", data/"expected_cost.csv", folder/"auction-in/archive_orders.csv"):
            rows = j.index(j.read(p), j.TRADE)
            del rows[key]
            replace(p, list(rows.values()))
        with self.assertRaisesRegex(ValueError, "fills.*keys"):
            j.validate_window(folder, j.JAN)

    def test_wrong_fee(self):
        folder = self.part()
        p = folder/"ledger-in/expected_cost.csv"
        rows = j.read(p)
        rows[0]["commission_usd"] = str(j.Q(rows[0]["commission_usd"])+j.Q(1,1000000))
        replace(p, rows)
        with self.assertRaisesRegex(ValueError, "commission_usd"):
            j.validate_window(folder, j.JAN)

    def test_zero_payment_is_a_key(self):
        folder = self.part("full")
        p = folder/"ledger-in/events.csv"
        rows = j.read(p)
        replace(p, [r for r in rows if not (r["date"] == j.END and r["amount_usd"] == "0")])
        with self.assertRaisesRegex(ValueError, "events.*keys"):
            j.validate_window(folder, j.END)

    def test_early_payment(self):
        folder = self.part()
        p = folder/"ledger-in/events.csv"
        future = j.read(self.work/"full/ledger-in/events.csv")[-1]
        replace(p, j.read(p)+[future])
        with self.assertRaisesRegex(ValueError, "events.*2020-01-31"):
            j.validate_window(folder, j.JAN)

    def test_wrong_plan(self):
        folder = self.part("full")
        p = folder/"plans.csv"
        rows = j.read(p)
        next(r for r in rows if r["scheduled_date"] == j.END)["scheduled_date"] = "2020-02-04"
        replace(p, rows)
        with self.assertRaisesRegex(ValueError, "payment"):
            j.validate_window(folder, j.END)

    def test_no_witness(self):
        folder = self.temp/"in"
        shutil.copytree(self.work/"H_2020-01-31-in", folder)
        (folder/"witness.json").unlink()
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            j.call(j.program("astra"), folder, self.temp/"out")
        self.assertFalse((self.temp/"out/targets.csv").exists())

    def test_duplicate_and_equivalent_price(self):
        rows = j.read(self.work/"prefix/ledger/holdings.csv")
        other = [dict(r, mark_usd=str(j.Q(r["mark_usd"]))) for r in reversed(rows)]
        j.same(rows, other, j.KEY, ("mark_usd",), "price")
        with self.assertRaisesRegex(ValueError, "key"):
            j.same(rows, other + [other[0]], j.KEY, ("mark_usd",), "price")

    def test_inconsistent_prefix(self):
        folder = self.part()
        p = folder/"ledger/state.csv"
        rows = j.read(p)
        rows[-1]["nav_usd"] = "1"
        replace(p, rows)
        with self.assertRaisesRegex(ValueError, "state.csv"):
            j.check_prefix(folder, self.work/"full")


if __name__ == "__main__":
    unittest.main(verbosity=2)
