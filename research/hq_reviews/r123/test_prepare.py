import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare as p


class Projection(unittest.TestCase):
    def test_alignment(self):
        v = {
            "year": "2019",
            "model": "B",
            "date": "2019-01-31",
            "ordinal": "1",
            "issue": "a",
            "field_2": "3",
            "field_3": "4",
        }
        a = {**v, "security_id": "old"}
        o = {**v, "qty": "3", "limit": "4"}
        self.assertEqual(p.bridge([a], [v], [o]), {"a": "old"})
        for rows in [
            ([a, {**a, "security_id": "new"}], [v, v], [o, o]),
            ([a], [v], [{**o, "qty": "4"}]),
            ([a], [v], []),
        ]:
            with self.assertRaises(ValueError):
                p.bridge(*rows)

    def test_no_retry(self):
        cases = p.candidates()
        self.assertEqual(len(cases), 11)
        self.assertNotIn(p.CLOSED, {p.ident(r) for r in cases})
        self.assertEqual(
            {p.ident(r) for r in cases if r["assignment"] == "control"}, p.CONTROL
        )
        self.assertEqual(
            [r["date"] for r in cases if r["pay_hint"] == "OUTSIDE"], ["2019-12-13"]
        )

    def test_scopes(self):
        folder = p.ROOT / "shared"
        assigned = set()
        for role, n in [("sol_1", 8), ("sol_3", 8), ("sol_4", 3)]:
            tasks = p.read(folder / (role + ".csv"))
            positions = p.read(folder / (role + "_positions.csv"))
            keys = {p.ident(r) for r in tasks}
            self.assertFalse(assigned & keys)
            self.assertEqual((len(positions), len(keys)), (n, 3))
            self.assertEqual(keys, {p.ident(r) for r in positions})
            self.assertTrue(
                all(
                    set(r) == {"year", "model", "date", "issue", "prior"}
                    and int(r["prior"]) > 0
                    for r in positions
                )
            )
            assigned.update(keys)
        self.assertEqual(len(assigned), 9)

    def test_claims(self):
        claims = p.read(p.ROOT / "shared/claims.csv")
        self.assertEqual(len(claims), 343)
        for r in claims:
            if r["rate"] != "UNKNOWN":
                self.assertEqual(
                    Fraction(r["amount"]), Fraction(r["rate"]) * int(r["prior"])
                )
            else:
                self.assertEqual(r["amount"], "UNKNOWN")
