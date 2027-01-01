"""Авторские проверки цены остатка на целой сетке"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r202 import feed
from r202.results.astra import api


def artificial():
    # Только математический пример, цена в центах, обе середины удвоены
    return dict(
        shares=100, d=1, side="BUY", mid2=18800, p0=9401, safe=9406, cap=5,
        signal_ns=0, delay_ms=0, arrival_ns=0, q0=0, g0=0,
        q10=100, g10=940686, lo=3, visible_hi=78, hi=78,
        blocks=[[100, 586, 1, 9]], tail_possible=False,
    )


def exhaustive(c, mark):
    # Только в тесте идем по всем количествам, сравнение в общем знаменателе
    n, d = c["shares"], c["d"]
    denom = n * c["mid2"]
    smallest = largest = None
    for q in range(c["lo"], c["hi"] + 1):
        for gross in feed.sections(c, q):
            price = d * (2 * gross - q * c["mid2"])
            rest = d * (n - q) * (mark - c["mid2"])
            loss = 10000 * (price + rest) + 6 * gross
            if smallest is None or loss < smallest[0]:
                smallest = loss, q, gross
            if largest is None or loss > largest[0]:
                largest = loss, q, gross
    assert smallest is not None and largest is not None
    return [(str(Fraction(x, denom)), {"q": q, "gross": g}) for x, q, g in (smallest, largest)]


class Envelope(unittest.TestCase):
    def test_panel_and_all_quantities(self):
        study = api.study()
        total = study["summary"]["overall"]
        self.assertEqual((total["paired"], total["no_mark"]), (792, 72))
        self.assertEqual(total["status"], {"PASS": 726, "FAIL": 44, "UNKNOWN": 22})
        self.assertEqual((total["missed_min"], total["missed_max"], total["changed_status"]), (10, 0, 0))
        marks = feed.marks()
        for c in feed.cases():
            r = study["cases"][c["id"]]
            mark = marks[c["signal_id"]]
            if mark is None:
                self.assertEqual(r["panel"], "NO_MARK")
                self.assertTrue(all(v is None for k, v in r.items() if k != "panel"))
                continue
            self.assertEqual(r["panel"], "PAIRED")
            self.assertEqual(exhaustive(c, mark), [
                (r["lo_bp"], r["min_at"]), (r["hi_bp"], r["max_at"]),
            ])
        sale = study["cases"]["AMZN-36000-SELL-500-0"]
        self.assertEqual(sale["min_at"], {"q": 415, "gross": 9302834})
        self.assertEqual(sale["lo_bp"], "47759251/5606500")

    def test_interior_maximum_changes_status(self):
        # 14 по 5 и 86 по 6 дают ровно 586, бюджет на весь заказ 940 центов
        r = api.envelope(artificial(), 18819)
        self.assertEqual(r["max_at"], {"q": 14, "gross": 131684})
        self.assertEqual(r["hi_bp"], "2351263/235000")
        self.assertEqual((r["endpoint_status"], r["status"]), ("PASS", "UNKNOWN"))

    def test_leftmost_tie(self):
        c = dict(artificial(), p0=9995, mid2=19988, safe=10000, g10=1000086)
        r = api.envelope(c, 20006)
        self.assertEqual(r["hi_bp"], r["endpoint_hi_bp"])
        self.assertEqual(r["max_at"], {"q": 14, "gross": 140000})

    def test_contradiction(self):
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.envelope(dict(artificial(), g10=940685), 18819)
