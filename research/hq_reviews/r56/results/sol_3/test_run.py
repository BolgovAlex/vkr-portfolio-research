import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from figure import write_figure
from geometry import Form, boundary_rows, polygon_rows, ranking
from run import (
    FEES, MODELS, PAIRS, claim_links, funds_tables, load_claims, load_positions,
    load_tables, terminal_books, valuation_tables,
)

ROOT = Path(__file__).resolve().parents[5]
FE = "2020-02-06/CUSIP.337932107"


class TestExitSensitivity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tables = load_tables(ROOT)
        cls.positions, cls.sold = load_positions(tables)
        cls.claims, cls.events = load_claims(tables, cls.positions)
        cls.books = terminal_books(tables, cls.positions, cls.claims)
        cls.funds, cls.gaps = funds_tables(cls.books, cls.claims)
        (cls.regions, cls.boundaries, cls.edges, cls.subsets, cls.switches, cls.envelopes) = (
            valuation_tables(cls.books, cls.claims, cls.events)
        )

    def test_exact_funds_and_fee(self):
        expected = {
            "B": (53_870_140_060, 44_495_559_900, 23_750_000, 98_389_449_960, 5),
            "H": (40_489_004_490, 55_519_834_590, 86_300_000, 96_095_139_080, 4),
            "M": (40_444_155_350, 55_630_433_880, 82_400_000, 96_156_989_230, 4),
        }
        fields = ("cash_micro", "proceeds_micro", "claims_micro", "value_micro", "zero_count")
        self.assertEqual(len(self.funds), 18)
        for row in self.funds:
            if row["fee_bp"] == 10:
                self.assertEqual(tuple(row[f] for f in fields), expected[row["model"]])
            self.assertEqual(row["value_micro"], row["mark_micro"] - row["exit_cost_micro"])
            self.assertEqual(row["actual_spendability"], "UNKNOWN")
        for row in self.gaps:
            self.assertEqual(row["full_gap_micro"], row["mark_gap_micro"] + row["exit_cost_contribution_micro"])
            self.assertEqual(row["full_gap_micro"], row["cash_gap_micro"] + row["proceeds_contribution_micro"]
                             + row["claims_contribution_micro"])
            self.assertEqual(row["status"], "PRO_FORMA" if row["fee_bp"] == 50 else "FIXED")

    def test_claim_errors_and_absent_securities(self):
        rows = claim_links(self.claims, self.positions, self.sold)
        outside = [r for r in rows if r["terminal_shares"] == 0]
        prior_sale = [r for r in outside if r["holding_status"] == "PRIOR_FULL_SALE"]
        positive = [r for r in rows if r["claims_micro"] > 0]
        self.assertEqual((len(rows), len(outside), len(prior_sale), len(positive)), (18, 13, 6, 5))
        self.assertTrue(all(r["zero_amount"] for r in outside))
        self.assertTrue(all(r["hypothetical_drop_prior_sale_delta_micro"] == 0 for r in prior_sale))
        self.assertEqual({r["symbol"] for r in positive}, {"FE", "JNJ"})
        for row in self.funds:
            self.assertEqual(row["drop_all_at_exit_delta_value_micro"], -row["claims_micro"])
            self.assertEqual(row["early_move_delta_available_micro"], row["claims_micro"])
            self.assertEqual(row["early_move_delta_value_micro"], 0)
            self.assertEqual(row["early_duplicate_delta_value_micro"], row["claims_micro"])

    def test_exact_square_and_edges(self):
        for fee in FEES:
            forms = {m: Form(*self.books[fee, m][:3]) for m in MODELS}
            cells = [r for r in self.regions if r["fee_bp"] == fee]
            self.assertEqual(len(cells), 6)
            strict = [r for r in cells if r["region_status"] == "STRICT_REGION"]
            self.assertEqual({r["order"] for r in strict}, {"B>H>M", "B>M>H"})
            self.assertEqual(sum(r["area"] for r in strict), 1)
            for row in strict:
                x, y = row["witness_x"], row["witness_y"]
                self.assertEqual(ranking(forms, x, y), row["order"])
                self.assertTrue(all(forms[m].value(x, y) == row[f"{m}_witness_value_micro"] for m in MODELS))
            for y in (0, 1):
                edge = [r for r in self.edges if r["fee_bp"] == fee and r["y"] == y]
                self.assertEqual([r["order"] for r in edge], ["B>H>M", "B>H>M", "B>H=M", "B>M>H", "B>M>H"])
                self.assertEqual(ranking(forms, edge[2]["witness_x"], y), "B>H=M")
        at_ten = next(r for r in self.regions if r["fee_bp"] == 10 and r["order"] == "B>H>M")
        boundary = next(r for r in self.boundaries if r["fee_bp"] == 10 and r["pair"] == "H-M")
        self.assertEqual(at_ten["area"], Fraction(4_679_914, 11_059_929))
        self.assertEqual((boundary["x_lo"], boundary["y_lo"], boundary["x_hi"], boundary["y_hi"]),
                         (Fraction(4_484_914, 11_059_929), 0, Fraction(4_874_914, 11_059_929), 1))
        self.assertEqual(boundary["order_on_boundary"], "B>H=M")

    def test_corner_touch_is_not_strict_region(self):
        forms = {"B": Form(100, 0, 0), "H": Form(0, 1, 1), "M": Form(2, 0, 0)}
        row = next(r for r in polygon_rows(forms) if r["order"] == "B>H>M")
        self.assertEqual((row["area"], row["region_status"]), (0, "TIE_ONLY_CLOSURE"))
        row = next(r for r in boundary_rows(forms, PAIRS) if r["pair"] == "H-M")
        self.assertEqual((row["boundary_status"], row["x_lo"], row["y_lo"]), ("POINT", 1, 1))

    def test_all_masks_and_minimal_changes(self):
        for row in self.subsets:
            fee, pair, x = row["fee_bp"], row["pair"], row["witness_x"]
            left, right = pair.split("-")
            a, b = self.books[fee, left], self.books[fee, right]
            gaps = []
            for mask in range(64):
                selected = [k for i, k in enumerate(self.events) if (mask >> i) & 1]
                left_value = a.cash + x * a.proceeds + sum(self.claims[left, e].amount for e in selected)
                right_value = b.cash + x * b.proceeds + sum(self.claims[right, e].amount for e in selected)
                gaps.append(left_value - right_value)
            self.assertEqual((row["negative_masks"], row["equal_masks"], row["positive_masks"]),
                             (sum(g < 0 for g in gaps), gaps.count(0), sum(g > 0 for g in gaps)))
            self.assertEqual((row["min_gap_at_witness_micro"], row["max_gap_at_witness_micro"]), (min(gaps), max(gaps)))
        for fee in FEES:
            changes = [r for r in self.switches if r["fee_bp"] == fee and r["minimality_basis"] == "OMIT"]
            self.assertEqual([(r["pair"], r["event_keys"], r["change"]) for r in changes],
                             [("H-M", FE, label) for label in ("TO_TIE", "STRICT_REVERSAL", "FROM_TIE")])
        middle = next(r for r in self.subsets if r["fee_bp"] == 10 and r["pair"] == "H-M"
                      and r["strict_reversal_masks"])
        self.assertEqual((middle["negative_masks"], middle["equal_masks"], middle["positive_masks"]), (32, 0, 32))
        self.assertEqual(middle["continuous_y_signs"], "NEGATIVE EQUAL POSITIVE")
        self.assertTrue(all(r["minimum_micro"] > 0 for r in self.envelopes if r["pair"].startswith("B-")))

    def test_amount_example_and_svg(self):
        x = Fraction(21, 50)
        h, m = (self.books[10, k] for k in ("H", "M"))
        self.assertEqual(h.value(x, 0) - m.value(x, 0), Fraction(-8_012_809, 5))
        self.assertEqual(h.value(x, 1) - m.value(x, 1), Fraction(11_487_191, 5))
        with TemporaryDirectory() as work:
            path = Path(work) / "recognition.svg"
            write_figure(path, {model: self.books[10, model] for model in MODELS})
            elements = ElementTree.parse(path)
            text = " ".join(elements.getroot().itertext())
            self.assertIn("40,55%", text)
            self.assertIn("44,08%", text)
            self.assertIn("С правом FE", text)

    def test_missing_hash_locked_input_stops(self):
        with TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, "STOP: недоступен вход.*Результат UNKNOWN"):
                load_tables(Path(work))
