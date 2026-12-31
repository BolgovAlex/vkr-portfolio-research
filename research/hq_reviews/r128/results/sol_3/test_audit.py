"""Проверка среза общей сессии на вымышленных месячных блоках"""

import unittest
from pathlib import Path

from audit import audit
from run import rights, units
from test_api import anchored, nominal


class Tape:
    FIRST = "2012-10-31"
    LAST = "2012-12-31"

    def __init__(self):
        a, b = "2012-10-31", "2012-11-30"
        d, e = "2012-12-03", "2012-12-31"
        first = "2012-11-01"
        self.blocks = [
            dict(day=a, start=None, span=[], nominal=[], actions=[]),
            dict(day=b, start=a, span=[a, first, b],
                 nominal=[nominal(first, anchor=a, kind="entry"), nominal(first, anchor=a), nominal(b, anchor=a)],
                 actions=[]),
            dict(day=e, start=b, span=[b, d, e],
                 nominal=[nominal(d, anchor=a), nominal(d, anchor=b, kind="entry"),
                          nominal(d, anchor=b), nominal(e, anchor=b)],
                 actions=[anchored(d, anchor=a, due="2013-02-01"),
                          anchored(d, anchor=b, due="2013-02-01"),
                          anchored("2012-12-04", anchor=a, due="2013-02-01")]),
            dict(day="2013-01-31", start=e, span=[e, "2013-01-02", "2013-01-31"],
                 nominal=[nominal("2013-01-02", anchor=b), nominal("2013-01-02", anchor=e, kind="entry"),
                          nominal("2013-01-02", anchor=e), nominal("2013-01-31", anchor=e)],
                 actions=[anchored("2013-01-02", anchor=b, due="2013-02-01")]),
            dict(day="2013-02-28", start="2013-01-31", span=["2013-01-31", "2013-02-01", "2013-02-28"],
                 nominal=[nominal("2013-02-01", anchor=e)], actions=[]),
        ]

    def frames(self, asof, root, *, include):
        if include != ("nominal", "actions"):
            raise AssertionError("incorrect include")
        return (f for f in self.blocks if f["day"] <= asof)


class BridgeTests(unittest.TestCase):
    def test_right_edge_is_cut_and_later_month_does_not_change_prefix(self):
        tree = Path("unused-synthetic")
        data = Tape()
        prefix = audit(data, tree, "2013-01-31", rights, units)
        full = audit(data, tree, "2013-02-28", rights, units)
        self.assertEqual(prefix["prefix"], full["prefix"])
        first = full["monthly"][0]
        self.assertEqual((first["bridge"], first["dividend_candidates"], first["shared_duplicate_cash_lower"]),
                         ("2012-12-03", 1, 1))
        self.assertEqual((first["pay_in_another_month"], first["known_planned_dates"]), (1, 1))

    def test_audit_passes_unobserved_expected_session_to_rights(self):
        data = Tape()
        data.blocks[1]["span"].insert(2, "2012-11-02")
        report = audit(data, Path("unused-synthetic"), "2012-12-31", rights, units)
        first = report["monthly"][0]
        self.assertEqual((first["calendar_gaps"], first["r128_basis_paths"]), (1, 1))
        self.assertEqual((first["dividend_candidates"], first["known_cash_rights"],
                          first["shared_duplicate_cash_lower"], first["known_planned_dates"]), (1, 0, 0, 1))
