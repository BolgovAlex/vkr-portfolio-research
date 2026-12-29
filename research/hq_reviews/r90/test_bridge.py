"""Проверка дат, видов остатков и пропусков на принятой проекции"""

import unittest
from unittest.mock import patch

import bridge


class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = bridge.load()

    def test_scope(self):
        tables = bridge.build(self.data)
        self.assertEqual([len(x[1]) for x in tables.values()], [99, 528, 0])
        col, rows = tables["positions"]
        blocked = [dict(zip(col, row)) for row in rows if row[col.index("status")] == "UNKNOWN"]
        self.assertEqual(len(blocked), 14)
        self.assertTrue(all(not r["outcome"] and r["entry_cents"] and r["exit_cents"] for r in blocked))
        self.assertTrue(any(all(r[key] == 0 for key in bridge.QTY) for r in blocked))

    def test_outside(self):
        name = bridge.ACTIVE
        r = self.data[name][1]
        k = r["year"], r["signal"], r["ordinal"]
        rows = [
            next(x for x in self.data[n] if (x["year"], x["signal"], x["ordinal"]) == k)
            for n in (bridge.ACTIVE, bridge.RIGHTS, bridge.OUTCOMES)
        ]
        with (
            patch.dict(rows[0], security_id="X"),
            patch.dict(rows[1], security_id="X"),
            patch.dict(rows[2], security_id="X"),
        ):
            self.assertEqual(len(bridge.build(self.data)["outside"][1]), 1)

    def test_duplicate(self):
        rows = self.data[bridge.LEDGER]
        with self.assertRaises(AssertionError):
            bridge.build({**self.data, bridge.LEDGER: rows + [rows[0]]})

    def test_wrong_date(self):
        with (
            patch.dict(self.data[bridge.OUTCOMES][0], entry="2018-12-31"),
            self.assertRaises(AssertionError),
        ):
            bridge.build(self.data)

    def test_fee(self):
        with patch.dict(self.data[bridge.BATCHES][1], fees_usd="0"), self.assertRaises(AssertionError):
            bridge.build(self.data)

    def test_quantity_change(self):
        with patch.dict(self.data[bridge.HOLDINGS][0], post_B="200"), self.assertRaises(AssertionError):
            bridge.build(self.data)

    def test_boundary(self):
        def lots(day, side):
            return {"Y": 9} if (day, side) in [(0, "post"), (1, "pre")] else {}

        table = {(d, "H", s): lots(d, s) for d in range(2) for s in ("pre", "post")}
        self.assertEqual(bridge.same_quantities([0, 1], table, "H"), {"Y": 9})
        table[1, "H", "pre"] = {}
        with self.assertRaises(AssertionError):
            bridge.same_quantities([0, 1], table, "H")


if __name__ == "__main__":
    unittest.main()
