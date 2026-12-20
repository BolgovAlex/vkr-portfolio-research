"""Подмены масштаба, статуса, направления и расчетного календаря A21."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from capacity_a21 import apply_cap, books_2020, min_volume
from inputs_a21 import as_json, auction_status, calendar, csv_rows, read_inputs
from sales import build_sales, sale_available


class A21Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, _ = read_inputs(*cls.inputs)
        _, cls.clocks = calendar(cls.raw["sessions"])
        cls.reports = {x["lag"]: x for x in csv_rows(cls.raw["a20_dates"])}
        cls.lag = csv_rows(cls.raw["a20_2020"])
        cls.books = books_2020(as_json(cls.raw["nominal"]), as_json(cls.raw["alternative"]))
        cls.cases = csv_rows(cls.raw["hq_sales"])
        cls.releases = csv_rows(cls.raw["settlement"])

    def status(self, row):
        return auction_status(row, self.reports[row["lag"]], self.clocks[row["signal"]])

    def test_integer_threshold_and_signed_sales(self):
        for bp in (1, 10):
            for signed in (21, -21):
                minimum = min_volume(signed, bp)
                self.assertEqual(apply_cap(signed, minimum - 1, bp)[2], 1)
                self.assertEqual(apply_cap(signed, minimum, bp)[1], signed)
                self.assertEqual(apply_cap(signed, minimum + 1, bp)[1], signed)
        self.assertEqual(apply_cap(-144, 136629, 10), (136, -136, 8))

    def test_unobserved_is_not_zero(self):
        self.assertEqual(apply_cap(21, None, 1), (None, None, None))
        self.assertEqual(apply_cap(21, 0, 1), (0, 0, 21))
        x = next(x for x in self.lag if x["volume_status"] == "unknown_missing_prior_symbol")
        self.assertEqual(self.status(x), ("unknown_missing_prior_symbol", None))
        with self.assertRaisesRegex(ValueError, "подстановка объема"):
            self.status({**x, "nasdaq_q_closing_shares": "0"})

    def test_future_volume_as_lag(self):
        x = next(x for x in self.lag if x["volume_status"] == "Q_positive")
        forged = {**x, "lag": x["planned_session"]}
        with self.assertRaisesRegex(ValueError, "сессии"):
            auction_status(forged, self.reports[x["lag"]], self.clocks[x["signal"]])

    def test_revised_report_after_signal(self):
        x = next(x for x in self.lag if x["next_session_assumption"] == "blocked_current_version_after_signal")
        self.assertEqual(self.status(x), ("Q_late", None))
        with self.assertRaisesRegex(ValueError, "поздняя версия"):
            self.status({**x, "next_session_assumption": "assumed_next_session_not_proven"})

    def test_wrong_identity_basis(self):
        x = next(x for x in self.lag if x["next_session_assumption"] == "assumed_next_session_not_proven")
        with self.assertRaisesRegex(ValueError, "идентичность и шкала"):
            self.status({**x, "basis_factor_on_lag": "2"})

    def test_buy_forged_as_expd_sale(self):
        cases = deepcopy(self.cases)
        cases[0]["signed_order"] = str(-int(cases[0]["signed_order"]))
        with self.assertRaisesRegex(ValueError, "ожидается продажа"):
            build_sales(self.books, cases, self.releases)

    def test_cannot_use_proceeds_on_settlement(self):
        bad = deepcopy(self.releases)
        trade = self.cases[0]["execution"]
        row = next(r for r in bad if r["trade_date"] == trade)
        row["candidate_first_open_with_proceeds"] = row["candidate_settlement_date"]
        with self.assertRaisesRegex(ValueError, "первого открытия"):
            build_sales(self.books, self.cases, bad)
        args = ("2020-05-01", "2020-05-05", "2020-05-06")
        proceeds = Decimal("9702.048512")
        self.assertEqual(sale_available(*args, "2020-05-01", proceeds), 0)
        self.assertEqual(sale_available(*args, "2020-05-05", proceeds), 0)
        self.assertEqual(sale_available(*args, "2020-05-06", proceeds), proceeds)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("probes.py BASE HQ")
    A21Probes.inputs = [Path(p).resolve() for p in sys.argv[1:]]
    unittest.main(argv=[sys.argv[0]])
