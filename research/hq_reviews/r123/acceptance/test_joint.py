import sys
import unittest
from fractions import Fraction
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
import portfolio as p


class Account(unittest.TestCase):
    def test_exact_unit(self):
        day = "2019-05-31"
        s = p.history("2019", "H", day)[-1]
        self.assertEqual(
            (s["prior"]["274"], s["claims"]["274"]), (15, Fraction("18.75"))
        )
        self.assertEqual(s["due"]["274"], "2019-06-17")
        self.assertEqual(s["evidence"]["274"]["match"], "PAY")
        self.assertEqual(s["nav"], Fraction("108989.708461"))
        self.assertEqual(
            s["nav"], sum(s[k] for k in ("stocks", "cash", "pending", "rights"))
        )
        self.assertTrue(all(r["status"] == "PENDING" for r in s["orders"]))

    def test_prefix(self):
        day = "2019-05-31"
        state = p.history("2019", "H", day)
        with TemporaryDirectory() as root:
            tmp = Path(root)
            for name in ("events.csv", "event-2019-05-31-274.json"):
                copyfile(p.OUTPUT / name, tmp / name)
            self.assertEqual(p.history("2019", "H", day, tmp), state)
            (tmp / "event-2019-05-31-274.json").write_text("{}")
            self.assertEqual(p.history("2019", "H", "2019-05-30", tmp), state[:-1])
            with self.assertRaisesRegex(ValueError, "274"):
                p.history("2019", "H", day, tmp)
        self.assertEqual(p.history("2019", "H", "2019-06-03")[:-1], state)

    def test_five_still_unknown(self):
        for model in "HBM":
            s = p.history("2020", model, "2020-10-08")[-1]
            self.assertIsNone(s["claims"]["3"])
            self.assertEqual(s["evidence"], {})
            self.assertIsNotNone(s["nav"])
        for d in ("2019-09-13", "2019-12-13"):
            s = p.history("2019", "B", d)[-1]
            self.assertIsNone(s["claims"]["107"])
            self.assertIsNone(s["due"]["107"])
            self.assertNotEqual(s["other"], 0)
            self.assertEqual(s["nominal"]["open_total"], "UNKNOWN")

    def test_only_due_day_or_only_rate(self):
        day = "2019-05-31"
        data = p.archive.inputs("2019", "H", day)
        for field in ("rate", "due"):
            corrections = p.accepted({day})
            corrections[day, "274"][field] = "UNKNOWN"
            s = p.recalculate(data, corrections)[0][-1]
            self.assertEqual(s["nominal"]["open_total"] == "UNKNOWN", field == "rate")
            self.assertEqual(s["nominal"]["due_total"] == "UNKNOWN", field == "due")
            self.assertEqual(s["nav"], Fraction("108989.708461"))

    def test_ex_and_payment(self):
        s = p.history("2021", "B", "2021-04-30")[-1]
        self.assertEqual(s["evidence"]["319"]["match"], "EX")
        self.assertEqual(s["claims"]["319"], 91 * Fraction("0.235"))
        t = p.history("2021", "B", "2021-10-07")[-1]
        self.assertEqual(t["claims"]["3"], 360 * Fraction("0.52"))
        self.assertEqual(t["evidence"]["3"]["match"], "PAY")

    def test_year_reset(self):
        q = p.history("2020", "B", "2019-12-31")[-1]
        self.assertEqual(q["nominal"]["open_total"], "0")
        self.assertEqual(q["positions"], {})
        self.assertEqual(q["nav"], 100000)

    def test_does_not_replace_known_terms(self):
        day = "2019-05-31"
        c = p.accepted({day})
        with self.assertRaises(ValueError):
            p.patch([{"date": day, "issue": "274", "rate": "1/2", "due": "UNKNOWN"}], c)

    def test_incomplete_evidence(self):
        cases = p.archive.read(p.ROOT / "shared/cases.csv")
        sol = p.RESULTS / "sol_1/output"
        job = next(r for r in cases if r["date"] == "2019-05-31")
        proof = next(
            r for r in p.archive.read(sol / "findings.csv") if r["date"] == job["date"]
        )
        for doc, rows in [
            ({**proof, "due": "2019-06-18"}, p.archive.read(sol / "sources.csv")),
            (proof, []),
        ]:
            answer = joint.evidence.resolve([job], [doc], rows)
            self.assertEqual(answer[0]["rate"], "UNKNOWN")

    def test_fill_fields_independently(self):
        day = "2019-05-31"
        c = p.accepted({day})
        complete = {"date": day, "issue": "274", "due": "2019-06-17", "rate": "1.25"}
        for missing in ("rate", "due"):
            old = {**complete, missing: "UNKNOWN"}
            after = p.patch([old], c)[0]
            self.assertEqual(Fraction(after["rate"]), Fraction("5/4"))
            self.assertEqual(after["due"], complete["due"])
            self.assertEqual(old[missing], "UNKNOWN")
            if missing == "due":
                self.assertEqual(after["rate"], "1.25")
            partial = {k: {**fact, missing: "UNKNOWN"} for k, fact in c.items()}
            self.assertEqual(p.patch([complete], partial), [complete])
        with self.assertRaisesRegex(ValueError, "due"):
            p.patch([{**complete, "due": "2019-06-18"}], c)
