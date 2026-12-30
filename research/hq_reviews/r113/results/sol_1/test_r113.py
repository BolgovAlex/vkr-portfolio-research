import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from math import fsum
from pathlib import Path

from audit import excess, limits, order_money
from blocks import block
from run import BASE, calculation, write_result
from study import drawdown


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


def block_rows():
    return [
        dict(model="H", budget="1", step=str(72 + i), nav=str(100 + 10 * i), nav_after=str(110 + 10 * i), gross="10")
        for i in range(12)
    ]


class BlockTest(unittest.TestCase):
    def test_exact_ratio_and_mean_pretrade_denominator(self):
        start, end, loss, turnover = block(block_rows())
        self.assertIs(type(start), int)
        self.assertIs(type(end), int)
        self.assertIs(type(loss), Fraction)
        self.assertIs(type(turnover), Fraction)
        self.assertEqual((start, end, loss, turnover), (100, 220, Fraction(-6, 5), Fraction(24, 31)))

    def test_missing_duplicate_mixed_or_discontinuous(self):
        base = block_rows()
        for index, field, value in (
            (2, "model", "M"), (1, "step", "72"), (6, "nav", "161"), (11, "gross", "-1"), (1, "gross", ""),
        ):
            with self.subTest(field=field, value=value):
                rows = deepcopy(base)
                rows[index][field] = value
                with self.assertRaises(ValueError):
                    block(rows)
        with self.assertRaises(ValueError):
            block(base[:-1])
        with self.assertRaises(ValueError):
            block([dict(row, step=str(int(row["step"]) + 1)) for row in base])

    def test_whole_loss_can_end_at_zero(self):
        rows = block_rows()
        rows[-1]["nav_after"] = "0"
        self.assertEqual(block(rows)[2], Fraction(1))

    def test_initial_mark_is_included_in_drawdown(self):
        rows = [
            dict(step=72, nav=100, nav_after=80),
            dict(step=73, nav=80, nav_after=90),
            dict(step=74, nav=90, nav_after=105),
            dict(step=75, nav=105, nav_after=100),
        ]
        result = drawdown(rows)
        self.assertEqual(result["max_drawdown"], Fraction(1, 5))
        self.assertEqual((result["peak_step"], result["trough_step"]), (71, 72))


class AuditTest(unittest.TestCase):
    def test_price_at_limit_and_buy_rejection_release(self):
        order = dict(
            model="H", step=72, key="Z001", active=1, selected=1, mark=2000, old=0, target=1, close=2100,
            initial=1, limit=2002, required=0, conditional=1, sent=1, price=2002, filled=1, after=1,
            units=12, dividend=0, sale=0,
        )
        metrics = order_money(order, blocked=False)
        self.assertEqual(metrics["buy_fills"], 1)
        self.assertEqual(metrics["paid"], 2002 * 10003)
        self.assertEqual(metrics["slippage"], 2 * 10000)
        refused = order_money(dict(order, price=2003, filled=0, after=0), blocked=False)
        self.assertEqual((refused["buy_fills"], refused["buy_refusals"], refused["paid"]), (0, 1, 0))
        self.assertEqual(refused["refused_buy_reserve"], 2002 * 10003)
        with self.assertRaisesRegex(ValueError, "filled"):
            order_money(dict(order, price=2003), blocked=False)

    def test_required_line_can_reduce_part_of_position_and_keeps_rights(self):
        state = dict(
            model="M", step=72, key="Z002", active=1, selected=1, mark=1000, old=10, target=7, close=900,
            initial=-3, limit=999, required=1, conditional=-3, sent=-3, price=999, filled=-3, after=7,
            units=50, dividend=500, sale=3 * 999 * 9997,
        )
        filled = order_money(state, blocked=False)
        self.assertEqual((filled["confirmed_sales"], filled["earned"], filled["sales"]), (1, 500, state["sale"]))
        refused = order_money(dict(state, price=998, filled=0, after=10, sale=0), blocked=True)
        self.assertEqual((refused["required_refusals"], refused["earned"], refused["retained_exit_names"]), (1, 500, 0))
        closed = order_money(
            dict(state, selected=0, target=0, initial=-10, conditional=-10, sent=-10,
                 filled=-10, after=0, sale=10 * 999 * 9997), blocked=False
        )
        self.assertEqual((closed["after_close"], closed["earned"]), (0, 500))

    def test_gate_blocks_buys_and_preserves_no_offer_as_none(self):
        row = dict(
            model="H", step=72, key="Z003", active=1, selected=1, mark=1000, old=0, target=2, close=1000,
            initial=2, limit=1001, required=0, conditional=2, sent=0, price=None, filled=0, after=0,
            units=0, dividend=0, sale=0,
        )
        result = order_money(row, blocked=True)
        self.assertEqual((result["gate_cut_shares"], result["buy_refusals"], result["reserve"]), (2, 0, 0))

    def test_limit_zero_and_intersection(self):
        self.assertEqual(limits(100, [10] * 8), (0, 0))
        self.assertEqual(excess(dict(old80=0, old10=0), "old"), {
            "80": False, "10": False, "both": False, "any": False,
        })
        self.assertEqual(excess(dict(close80=-1, close10=-1), "close"), {
            "80": True, "10": True, "both": True, "any": True,
        })


class PublicationTest(unittest.TestCase):
    def test_statuses_for_missing_or_changed_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            self.assertEqual(write_result(root, output), "UNKNOWN")
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("bad\n", encoding="utf-8")
            self.assertEqual(write_result(root, output), "STOP")
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["scope"]["annual_risk_m04"], "UNKNOWN")
            self.assertFalse((output / "blocks.csv").exists())

    def test_modules_import_by_path(self):
        code = """
import importlib.util
import pathlib
import sys
before = sys.path[:]
for path in pathlib.Path(sys.argv[1]).glob('*.py'):
    if not path.name.startswith('test_'):
        spec = importlib.util.spec_from_file_location('r113_test_' + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
assert before == sys.path
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(HERE)],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(result.stdout, "")


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculation(ROOT)

    def test_132_blocks_carry_and_telescope(self):
        self.assertEqual([len(x) for x in self.tables], [132, 9, 3, 48, 1584, 528, 32])
        for model, x in self.receipt["chains"].items():
            rows = [r for r in self.tables[0] if r["model"] == model]
            self.assertEqual(len(rows), 44)
            self.assertEqual([r["end_nav"] for r in rows[:-1]], [r["start_nav"] for r in rows[1:]])
            self.assertAlmostEqual(fsum(r["log_growth"] for r in rows), x["log_growth"], delta=1e-14)
            self.assertEqual(sum(r["turnover"] for r in rows) / 44, x["mean_block_turnover"])

    def test_first_separation_and_money_identity(self):
        for field in ("target", "initial", "conditional", "sent", "filled", "after", "nav_after"):
            self.assertEqual(self.receipt["first_differences"][field]["step"], 72)
        self.assertEqual(self.receipt["first_differences"]["nav"]["step"], 73)
        self.assertEqual(self.receipt["same_h_m_selection_steps"], 528)
        self.assertEqual(self.receipt["same_h_m_holdings_steps"], 72)
        self.assertEqual(self.tables[5][0]["change_in_nav_gap"], 207474598)
        for row in self.tables[5]:
            delta = row["revaluation_m_minus_h"] - row["fee_m_minus_h"] - row["slippage_m_minus_h"] + row["earned_m_minus_h"]
            self.assertEqual(row["change_in_nav_gap"], delta)

    def test_tail_set_change_reverses_normalised_h_m_result(self):
        for row in self.tables[2]:
            for suffix in ("", "_micro"):
                self.assertEqual(row["own_difference" + suffix], row["same_first_set" + suffix] + row["change_second_set" + suffix])
                self.assertEqual(row["own_difference" + suffix], row["same_second_set" + suffix] + row["change_first_set" + suffix])
        hm = self.tables[2][0]
        self.assertEqual(hm["common_blocks"], "15,43")
        self.assertGreater(hm["same_first_set"], 0)
        self.assertLess(hm["same_second_set"], 0)
        self.assertEqual(self.receipt["chains"]["B"]["losing_blocks"], 0)

    def test_guarantee_compared_before_rights_not_at_close(self):
        rows = self.tables[3]
        before = [r for r in rows if r["gate"] == "ADMITTED" and r["stage"] == "before_rights"]
        end = [r for r in rows if r["gate"] == "ADMITTED" and r["stage"] == "close"]
        self.assertEqual([r["over_any"] for r in before], [0, 0, 0])
        self.assertEqual([r["over_any"] for r in end], [140, 73, 17])
        self.assertEqual(self.receipt["technical_stops"], 0)


if __name__ == "__main__":
    unittest.main()
