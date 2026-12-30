import unittest
from fractions import Fraction as F

import joint


def path(signal="2021-10-29", old="100", bad=False):
    return {
        "signal": signal,
        "issue": "1",
        "date": "2021-12-01",
        "old": old,
        "quote": "BASIS" if bad else ("OK" if old else "BAR"),
        "factor": "" if bad else "1",
        "basis_failure": str(int(bad)),
        "cash_failure": "0",
    }


def event(row, split=False):
    return {
        f: row[f] for f in ("issue", "date", "signal", "basis_failure", "cash_failure")
    } | {
        "entry": str(int(row["signal"] == "2021-11-30")),
        "kind": "splits" if split else "dividends",
        "status": "quantity_split_with_document"
        if split
        else "cash_amount_and_payable_supported",
        "factor": "2" if split else "1",
        "cash": "" if split else "0.375",
        "due": "" if split else "2021-12-15",
        "fix": "",
        "fix_due": "",
    }


def calc(rows, events=(), n=3, cta=""):
    source = (
        {"issue": "1", "date": rows[0]["date"], "cta": cta, "anchor": "", "extra": ""}
        if cta
        else {}
    )
    result = joint.rules.decide(rows, source)
    patch = {k: str(v) for k, v in result.items()} | {
        "issue": "1",
        "date": rows[0]["date"],
    }
    return joint.reconcile(rows, source, result, patch, events, n)


class Chain(unittest.TestCase):
    def setUp(self):
        self.pair = [path(), path("2021-11-30")]

    def test_split_once(self):
        self.assertEqual(
            calc(self.pair, [event(r, True) for r in self.pair])[0]["factor_after"], 6
        )

    def test_right_once(self):
        report = calc(self.pair, [event(r) for r in self.pair])[-1]
        self.assertEqual(
            (report["old_right"], report["new_right"], report["free_delta"]),
            (F(9, 8), 0, 0),
        )

    def test_gap(self):
        _, use, _, _ = calc([path(old="", bad=True)], cta="11")
        self.assertEqual((use["main"], use["usable"]), (11, False))

    def test_no_reset(self):
        step, _, _, _ = calc([path(old="", bad=True)])
        _, use, _, right = calc(
            self.pair, [event(r) for r in self.pair], n=step["factor_after"]
        )
        self.assertEqual(
            (use["usable"], right["old_right"], right["new_right"]), (False, None, 0)
        )

    def test_conflict(self):
        _, use, pair, _ = calc(self.pair, cta="99")
        self.assertEqual(
            (use["main"], pair["common"], use["usable_cta"], pair["cta_first"]),
            (None, None, True, 99),
        )

    def test_order(self):
        pair = [path(), path("2021-11-30", "99.99")]
        report = calc(pair[::-1], cta="100")[2]
        self.assertEqual(
            (report["delta"], report["bp"], report["common"]), (-F(1, 100), -1, 100)
        )

    def test_thresholds(self):
        for sign in (-1, 1):
            for d, bp, expect in [
                ("0.009", "0.99", (0, 0, 0)),
                ("0.01", "1", (0, 0, 0)),
                ("0.011", "1.1", (1, 1, 0)),
                ("0.1", "10", (1, 1, 0)),
                ("0.101", "10.1", (1, 1, 1)),
            ]:
                self.assertEqual(joint.compare(sign * F(d), sign * F(bp)), expect)

    def test_prefix(self):
        rows = [path()]
        first = calc(rows)
        calc(
            [path() | {"date": "2021-12-02", "old": "2", "basis_failure": "1"}],
            n=first[0]["factor_after"],
        )
        self.assertEqual(calc(rows), first)

    def test_wrong_override(self):
        rows = [path()]
        result = joint.rules.decide(rows, {})
        with self.assertRaises(ValueError):
            joint.reconcile(
                rows,
                {},
                result,
                {"issue": "1", "date": "2021-12-01", "main": "", "cta_first": "100"},
                [],
                1,
            )

    def test_cross_issue(self):
        with self.assertRaises(ValueError):
            calc([path()], [event(path()) | {"issue": "2"}])
