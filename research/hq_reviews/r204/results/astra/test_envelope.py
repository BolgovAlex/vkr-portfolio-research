"""Проверки закрытого шага без вызова торгового движка"""

from itertools import product
from math import prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r204 import feed
from r204.results.astra import api


def direct(rows, buys):
    # Исходные пять частей D при фиксированных продажах
    result = 0
    for r in rows:
        n, s, g, a = (r[key] for key in ("n", "s", "g", "a"))
        q = buys[r["security"]] if a > 0 else r["q"]
        result += q * (r["limit"] - r["m"]) * feed.CENT + 3 * abs(q) * r["limit"]
        for gap in (n - s, s - g, g - a, a - q):
            result += gap * (r["v"] - r["m"]) * feed.CENT
    return result


class Envelope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = api.study()

    def test_primary(self):
        summary = self.data["summary"]
        self.assertEqual(summary["overall"]["primary_reversals"], 1)
        self.assertEqual(summary["overall"]["possible_reversals"], 3)
        self.assertEqual(summary["overall"]["primary_reversals_if_reduced"], 0)
        models = summary["by_model"]
        m = models["M"]
        self.assertEqual((m["guard"], m["guard_half"], m["guard_none"]),
                         (619162, -2446557, -3984036))
        self.assertEqual((m["gate_shares"], m["approved_shares"]), (60, 60))
        self.assertEqual(models["B"]["missed_width"], 20825988)
        self.assertEqual(models["H"]["one_share_short_reversals"]["TEST_L"], 449215)
        self.assertEqual(m["one_share_short_reversals"]["TEST_E"], -54141)

    def test_money_and_corners(self):
        seen = set()
        for c in feed.cases():
            r = self.data["cases"][c["id"]]
            rows = list(feed.lines(c))
            reference = c["start"] + sum(
                x["t"] * (x["v"] - x["m"]) * feed.CENT
                + x["h"] * c["dividends"].get(x["security"], 0) for x in rows
            )
            self.assertEqual(r["actual"], reference - c["nav"])
            if c["queue"] in seen:
                continue
            seen.add(c["queue"])
            caps = {x["security"]: x["a"] for x in rows if x["a"] > 0}
            self.assertEqual(r["combinations"], prod(a + 1 for a in caps.values()))
            corners = [direct(rows, dict(zip(caps, qs)))
                       for qs in product(*[(0, a) for a in caps.values()])]
            self.assertEqual((r["lo"], r["hi"]), (min(corners), max(corners)))
            self.assertEqual(direct(rows, r["min_at"]), r["lo"])
            self.assertEqual(direct(rows, r["max_at"]), r["hi"])
            if c["gate"] == "BREACH":
                self.assertEqual((r["combinations"], r["min_at"], r["max_at"]), (1, {}, {}))
        self.assertEqual(len(seen), 12)

    def test_zero_and_multiplicity(self):
        # Два независимых ответа с одинаковым вкладом нельзя склеивать
        bounds = {"no_buys": -1, "increment": {"x": 1, "y": 1, "z": 0}, "combinations": 12}
        approved = {"x": {"a": 1}, "y": {"a": 1}, "z": {"a": 2}}
        self.assertEqual(api._signs(approved, bounds), {"NEG": 3, "ZERO": 6, "POS": 3})

    def test_ticket_and_price(self):
        c = next(c for c in feed.cases() if c["id"] == "H/guard_half")
        self.assertIsNone(c["fills"]["TEST_G"]["price"])
        self.assertEqual(api.envelope(c)["increment"]["TEST_G"], 854937)
        c["approved"]["TEST_G"]["a"] = None
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.envelope(c)
        c["approved"]["TEST_G"]["a"] = 1
        c["fills"]["TEST_G"]["fee"] = 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.envelope(c)
