"""Проверки времени, денег и границы бюджета"""

from pathlib import Path
import sys, unittest
from unittest.mock import patch
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r202.acceptance import app
from r202 import feed


class Joint(unittest.TestCase):
    def test_isolation(self):
        with patch.object(feed, "marks", side_effect=AssertionError):
            text = app.inspect("AMZN-37800-BUY-2000-1000", False)
            self.assertNotIn("Через полчаса", text)
        self.assertIn("NO_MARK", app.inspect("AMZN-55800-BUY-100-0", True))

    def test_no_mark_cash(self):
        for key, text in [
            ("AMZN-55800-BUY-100-0", "22 127,636300"),
            ("AMZN-55800-SELL-500-0", "72 932,213770 .. 110 489,243280"),
        ]:
            c = next(x for x in feed.cases() if x["id"] == key)
            before = app.inspect(key, False)
            after = app.inspect(key, True)
            self.assertIn(text, before)
            self.assertTrue(after.startswith(before + "\nNO_MARK"))
            row, entries = app.evaluate(c, app.on_arrival(c), None)
            self.assertNotIn("lo_bp", row)
            self.assertFalse(entries)
            for k in ("amount_lo_micros", "amount_hi_micros"):
                self.assertEqual(row[k], c[k])

    def test_boundary(self):
        c = next(row for row in feed.cases() if row["id"] == "AMZN-37800-BUY-2000-1000")
        limits = app.on_arrival(c)
        self.assertEqual(app.budget(limits, Q(limits["sure_through"])), feed.PASS)
        self.assertEqual(app.budget(limits, 27), feed.UNKNOWN)
        self.assertEqual(app.budget(limits, 32), feed.FAIL)
        with self.assertRaisesRegex(ValueError, "пропуск отметки"):
            app.evaluate(c, limits, None)

    def test_sale(self):
        c = next(
            row for row in feed.cases() if row["id"] == "MSFT-37800-SELL-10000-1000"
        )
        r, ledgers = app.evaluate(c, app.on_arrival(c), 6169 + 10)
        self.assertEqual(r["order"], "LOSS")
        self.assertEqual(
            Q(ledgers[0]["cash"]["sale_receivable_cents"]), Q(30837204 * 9997, 10000)
        )
        self.assertEqual(Q(ledgers[0]["cash"]["spendable_delta_cents"]), 0)


if __name__ == "__main__":
    unittest.main()
