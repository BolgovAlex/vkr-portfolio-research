"""Авторские проверки фаз, точных корней и пропусков входа"""

import csv
import hashlib
import io
import json
import re
import unittest
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from r100_money import (
    InputIssue, affine_zero, common_orders, order_change, stages, valuation, value_log,
)
from run import BASE, CLAIMS_COLUMNS, MANIFEST, R100, STAGES_COLUMNS, main


ROOT = Path(__file__).resolve().parents[5]


def _csv(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def _with_blanks():
    data = {p: (ROOT / p).read_bytes() for p in (R100 / "shared/end.csv", R100 / "shared/months.csv")}
    for p, expected, field in (
        (R100 / "shared/end.csv", {"year": "2019", "model": "B", "b": "10", "f": "3"}, "cash_micro"),
        (R100 / "shared/months.csv", {"year": "2020", "model": "B", "month": "1"}, "rights_micro"),
    ):
        reader = csv.DictReader(io.StringIO(data[p].decode("utf-8")))
        out = io.StringIO(newline="")
        writer = csv.DictWriter(out, reader.fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            if all(row[k] == v for k, v in expected.items()):
                row[field] = ""
            writer.writerow(row)
        data[p] = out.getvalue().encode("utf-8")
    data[MANIFEST] = "\n".join(f"{hashlib.sha256(v).hexdigest()}  {p}" for p, v in data.items()).encode("utf-8")

    class InputCopy:
        def __truediv__(self, path):
            body = data[path]
            return SimpleNamespace(read_bytes=lambda: body, read_text=lambda *, encoding: body.decode(encoding))

    return InputCopy()


def _row(records, **selectors):
    return next(row for row in records if all(row[k] == v for k, v in selectors.items()))


class ClosingValuation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.output = Path(temporary.name) / "standard"
        if main(ROOT, cls.output) != 0:
            raise AssertionError((cls.output / "summary.json").read_text(encoding="utf-8"))
        cls.summary = json.loads((cls.output / "summary.json").read_text(encoding="utf-8"))
        cls.stages = _csv(cls.output / "stages.csv")
        cls.claims = _csv(cls.output / "claims.csv")
        cls.pairs = _csv(cls.output / "stage_order.csv")
        cls.ranks = _csv(cls.output / "common_orders.csv")

    def test_exact_sale_basis_and_old_cash_unchanged(self):
        values = {
            "cash_micro": F(40), "sales_micro": F(5), "rights_micro": F(3), "stocks_micro": F(99),
            "nav_micro": F(147), "date": "2019-12-31",
        }
        result = valuation(values, 10, 3)
        p = F(99) * F(999, 1000) * F(9997, 10000)
        self.assertEqual(result["net_micro"], p)
        self.assertEqual(result["after_sales_micro"], 45 + p)
        self.assertEqual(result["value_micro"], 48 + p)
        self.assertEqual(result["cash_micro"], 40)
        self.assertEqual(sum(result[f"{part}_share_of_value"]
                             for part in ("cash", "archived_sales", "exit_net", "rights")), 1)

    def test_zero_stock_and_partial_roles(self):
        r = stages({}, {"date": "2019-12-31", "nav_micro": 10, "cash_micro": 3,
                        "sales_micro": 2, "rights_micro": 5, "stocks_micro": 0}, 500, 50)
        self.assertEqual((r["cash_micro"], r["after_sales_micro"], r["value_micro"], r["net_micro"]),
                         (3, 5, 10, 0))
        self.assertIsNone(r["actual_spendable_micro"])
        partial = stages({}, {"date": "2019-12-31", "cash_micro": 10, "sales_micro": None,
                              "rights_micro": 2, "stocks_micro": 21}, 10, 3)
        self.assertEqual(partial["status"], "UNKNOWN")
        self.assertEqual(partial["cash_micro"], 10)
        self.assertIsNotNone(partial["net_micro"])
        self.assertIsNone(partial["after_sales_micro"])
        self.assertIsNone(partial["value_micro"])

    def test_invalid_archive_or_exit_control_is_stopped(self):
        with self.assertRaisesRegex(InputIssue, "ARCHIVED_NAV_IDENTITY_FAILURE"):
            valuation({"cash_micro": 10, "sales_micro": 0, "rights_micro": 0,
                       "stocks_micro": 3, "nav_micro": 100}, 10, 3)
        with self.assertRaisesRegex(InputIssue, "PREPARED_EXIT_MISMATCH/net_micro"):
            stages({}, {"cash_micro": 10, "sales_micro": 0, "rights_micro": 0,
                        "stocks_micro": 3, "net_micro": 4}, 0, 0)

    def test_root_at_both_closed_edges_and_flat_cases(self):
        for base, rights, expected in ((0, 4, F(0)), (-4, 4, F(1))):
            a, b, status, root, algebraic = affine_zero(base, rights)
            self.assertEqual((status, root, algebraic), ("ROOT", expected, expected))
            self.assertEqual(base + rights * root, 0)
            self.assertLessEqual(a, b)
        self.assertEqual(affine_zero(0, 0), (0, 0, "ALL", None, None))
        self.assertEqual(affine_zero(5, 0), (5, 5, "NONE", None, None))
        self.assertEqual(affine_zero(2, 1), (2, 3, "NONE", None, F(-2)))
        self.assertEqual(affine_zero(0, None), (None, None, "UNKNOWN", None, None))

    def test_threshold_equality_classified_without_rounding(self):
        self.assertEqual(value_log(201, 200)[1], "AT_OR_ABOVE_POSITIVE")
        self.assertEqual(value_log(200, 201)[1], "AT_OR_BELOW_NEGATIVE")
        self.assertEqual(value_log(F(201) - F(1, 10**45), 200)[1], "BETWEEN")
        self.assertEqual(value_log(1, 0), (None, "UNKNOWN"))
        self.assertEqual(order_change("GT", "EQ"), "TIE_INTRODUCED")
        self.assertEqual(order_change("EQ", "LT"), "TIE_RESOLVED")
        self.assertEqual(order_change("EQ", "EQ"), "SAME")

    def test_compared_stages_and_original_baselines(self):
        f = self.summary["findings"]
        self.assertEqual(self.summary["base_commit"], BASE)
        self.assertEqual((f["stage_rows"], f["end_pair_rows"], f["claim_rows"], f["monthly_dates"]),
                         (270, 270, 108, 36))
        self.assertEqual(f["stage_moves"]["cash_to_after_sales"], {"FLIP": 210, "SAME": 60})
        self.assertEqual(f["stage_moves"]["after_sales_to_value"], {"SAME": 270})
        self.assertEqual(f["stage_moves"]["nav_to_value"], {"SAME": 270})
        for row in self.stages:
            self.assertEqual(F(row["value_micro"]), F(row["after_sales_micro"]) + F(row["rights_micro"]))
            if (row["b"], row["f"]) == ("0", "0"):
                self.assertEqual(F(row["nav_micro"]), F(row["value_micro"]))

    def test_pair_decomposition_and_only_rights_change_with_v(self):
        for r in self.pairs:
            self.assertEqual(F(r["after_sales_gap_micro"]) - F(r["cash_gap_micro"]),
                             F(r["archived_sales_gap_micro"]) + F(r["exit_net_gap_micro"]))
            self.assertEqual(F(r["value_gap_micro"]) - F(r["after_sales_gap_micro"]), F(r["rights_gap_micro"]))
        expected = {
            ("2020", "1", "B-M"): F(66195114743, 79950000000),
            ("2020", "1", "B-H"): F(8122849143, 15620000000),
            ("2020", "7", "B-H"): F(19459720713, 68320000000),
            ("2020", "7", "H-M"): F(1728736699, 2999250000),
        }
        roots = {(r["year"], r["month"], r["pair"]): F(r["v"]) for r in self.claims if r["status"] == "ROOT"}
        self.assertEqual(roots, expected)
        for r in self.claims:
            a, delta, w = (F(r[k]) for k in ("gap_v0_micro", "rights_gap_micro", "gap_v1_micro"))
            self.assertEqual((F(r["low_micro"]), F(r["high_micro"])), (min(a, w), max(a, w)))
            self.assertEqual(a + delta, w)
        f = self.summary["findings"]
        self.assertEqual((f["zero_rights_gap"], f["two_zero_rights"], f["zero_gap_v0"]), (7, 6, 0))
        self.assertEqual(F(f["largest_full_assumption_error"]["max_full_assumption_error_micro"]), 391_540_000)

    def test_same_v_order_and_boundary_ties(self):
        july = [r for r in self.ranks if (r["year"], r["month"]) == ("2020", "7")]
        self.assertEqual([r["order"] for r in july if r["interval_type"] == "OPEN"],
                         ["M>B>H", "M>H>B", "H>M>B"])
        self.assertEqual([r["order"] for r in july if r["interval_type"] == "POINT" and "=" in r["order"]],
                         ["M>B=H", "H=M>B"])
        self.assertEqual([r["leaders"] for r in self.summary["findings"]["leader_changes"]],
                         [["B", "H"], ["M", "H"]])
        synthetic = {m: {"after_sales_micro": 10, "rights_micro": 1} for m in "HBM"}
        single = common_orders({"date": "2020-01-31"}, synthetic, [])
        self.assertTrue(all(r["order"] == "B=H=M" for r in single))

    def test_blank_dependency_preserves_other_components_and_other_pairs(self):
        with TemporaryDirectory() as name:
            out = Path(name)
            self.assertEqual(main(_with_blanks(), out), 0)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "UNKNOWN")
            k = {"year": "2019", "model": "B", "b": "10", "f": "3"}
            a = _row(_csv(out / "stages.csv"), **k)
            b = _row(self.stages, **k)
            self.assertEqual((a["status"], a["cash_micro"], a["after_sales_micro"], a["value_micro"]),
                             ("UNKNOWN", "", "", ""))
            self.assertEqual((a["rights_micro"], a["net_micro"]), (b["rights_micro"], b["net_micro"]))
            k["f"] = "0"
            self.assertEqual(_row(_csv(out / "stages.csv"), **k), _row(self.stages, **k))
            altered = _csv(out / "claims.csv")
            k = {"year": "2020", "month": "1", "pair": "B-M"}
            a, b = _row(altered, **k), _row(self.claims, **k)
            self.assertEqual(a["gap_v0_micro"], b["gap_v0_micro"])
            self.assertEqual((a["status"], a["v"], a["high_micro"], a["gap_v1_micro"]), ("UNKNOWN", "", "", ""))
            k["pair"] = "H-M"
            self.assertEqual(_row(altered, **k), _row(self.claims, **k))

    def test_repeat_contract_fields_and_links(self):
        with TemporaryDirectory() as name:
            out = Path(name)
            self.assertEqual(main(ROOT, out), 0)
            for path in self.output.iterdir():
                self.assertEqual(path.read_bytes(), (out / path.name).read_bytes())
            for name, headers in (("stages", STAGES_COLUMNS), ("claims", CLAIMS_COLUMNS)):
                with (out / f"{name}.csv").open(newline="", encoding="utf-8") as file:
                    self.assertEqual(tuple(next(csv.reader(file)))[:len(headers)], headers)
            for link in re.findall(r"\[[^]]+\]\(([^)]+)\)", (out / "section.md").read_text(encoding="utf-8")):
                self.assertTrue((out / link).is_file(), link)
