from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bridge import account
from fixture import fixture_rights
from reconcile import AMOUNTS, calculate
from run import INPUT_DIR, INPUTS, load_pinned, run


ROOT = HERE.parents[4]


class BridgeTest(unittest.TestCase):
    def cash_file(self, folder, cash, reserve):
        (folder / "cash.csv").write_text(
            f"model,cash_micro,reserve_micro,scope\nH,{cash},{reserve},SYNTHETIC_ONLY\n",
            encoding="utf-8",
        )

    def test_exact_balance_and_fees_consumed_once(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            self.cash_file(folder, 100, 90)
            position = {"buy_micro": 80, "sales_micro": 55, "fees_micro": 3, "equity_micro": 300}
            keep = {"old_micro": 10, "earned_micro": 4, "paid_micro": 0, "open_micro": 14}
            plan = dict(keep, paid_micro=6, open_micro=8)
            start = {"cash_micro": 20, "pending_micro": 55, "open_micro": 14, "equity_micro": 300,
                     "nav_micro": 389, "unused_reserve_micro": 10}
            self.assertEqual(account(folder, "H", position, keep), start)
            self.assertEqual(account(folder, "H", position, plan),
                             dict(start, cash_micro=26, open_micro=8))

    def test_neither_pending_nor_close_payment_funds_buys(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            position = {"buy_micro": 51, "sales_micro": 1000, "equity_micro": 100}
            plan = {"old_micro": 1000, "earned_micro": 0, "paid_micro": 1000, "open_micro": 0}
            self.cash_file(folder, 100, 50)
            with self.assertRaisesRegex(ValueError, "резерв"):
                account(folder, "H", position, plan)
            self.cash_file(folder, 50, 100)
            with self.assertRaisesRegex(ValueError, "кассу"):
                account(folder, "H", position, plan)
            self.cash_file(folder, 50, 50)
            exact = account(folder, "H", dict(position, buy_micro=50), plan)
            self.assertEqual((exact["cash_micro"], exact["pending_micro"], exact["unused_reserve_micro"]),
                             (1000, 1000, 0))

    def test_missing_cash_and_invalid_money(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            pos = {"buy_micro": 0, "sales_micro": 0, "equity_micro": 20}
            rights = {"old_micro": 0, "earned_micro": 1, "paid_micro": 0, "open_micro": 1}
            with self.assertRaisesRegex(ValueError, "входной кассы"):
                account(folder, "H", pos, rights)
            self.cash_file(folder, 50, 50)
            with self.assertRaisesRegex(ValueError, "баланс"):
                account(folder, "H", pos, dict(rights, open_micro=0))
            with self.assertRaisesRegex(ValueError, "целым"):
                account(folder, "H", dict(pos, buy_micro=True), rights)
            with self.assertRaisesRegex(ValueError, "Неизвестная книга"):
                account(folder, "X", pos, rights)


class SessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loaded = load_pinned(ROOT)
        cls.tables = calculate(ROOT / INPUT_DIR, cls.loaded)
        cls.ledger = {(r["model"], r["method"], r["policy"], r["tick"]): r
                      for r in cls.tables["ledger.csv"]}

    def test_ledger_covers_each_synthetic_slice(self):
        self.assertEqual(len(self.ledger), 240)
        nav = {"H": (96238791571, 98576251571, 95375992347),
               "B": (98533284116, 102208384116, 98561326018),
               "M": (96299713233, 98908893233, 95552864605)}
        for book, known in nav.items():
            first = self.ledger[book, "LOCKED", "PLAN_CLOSE", 0]["nav_micro"]
            locked = self.ledger[book, "LOCKED", "PLAN_CLOSE", 19]["nav_micro"]
            retro = self.ledger[book, "RESTATED", "PLAN_CLOSE", 19]["nav_micro"]
            self.assertEqual((first, locked, retro), known)
        for row in self.ledger.values():
            self.assertTrue(all(type(row[name]) is int for name in AMOUNTS))
            self.assertEqual(row["nav_micro"], sum(row[name] for name in AMOUNTS[:4]))
            if row["tick"] == 19 and row["method"] == "RESTATED":
                self.assertEqual(row["pending_micro"], 0)

    def test_fe_moves_only_between_cash_and_rights(self):
        transfers = {r["model"]: r for r in self.tables["fe_transfer.csv"]}
        for book, fee_transfer in {"H": 68250000, "B": 0, "M": 64350000}.items():
            self.assertEqual(transfers[book]["delta_cash_micro"], fee_transfer)
            self.assertEqual(transfers[book]["delta_open_micro"], -fee_transfer)
            self.assertEqual(transfers[book]["delta_nav_micro"], 0)
            self.assertEqual(transfers[book]["delta_unused_reserve_micro"], 0)
        with self.assertRaisesRegex(ValueError, "FE"):
            fixture_rights("B", "STRICT", {}, self.loaded["old.csv"], {})

    def test_component_changes_and_first_rank_switches(self):
        by_key = {(r["model"], r["policy"], r["component"]): r
                  for r in self.tables["component_shifts.csv"]}
        expected = {"cash_micro": (1, 19, 51012559178), "pending_micro": (3, 16, -22202417276),
                    "equity_micro": (1, 11, -37355620000), "nav_micro": (1, 19, -3647058098),
                    "unused_reserve_micro": (1, 19, 51012559178), "open_micro": ("", "", 0)}
        for name, anchor in expected.items():
            row = by_key["B", "PLAN_CLOSE", name]
            self.assertEqual((row["first_tick"], row["peak_tick"], row["peak_delta_micro"]), anchor)
        rows = self.tables["ranks.csv"]
        self.assertEqual(len(rows), 80)
        for row in rows:
            expected_cash = "B>M>H" if row["method"] == "RESTATED" and 5 <= row["tick"] < 18 else "B>H>M"
            self.assertEqual((row["cash_rank"], row["nav_rank"]), (expected_cash, "B>M>H"))

    def test_each_revision_reconciles_without_double_count(self):
        rows = self.tables["decomposition.csv"]
        self.assertEqual(len(rows), 57)
        most = min(rows, key=lambda r: r["revision_micro"])
        self.assertEqual((most["tick"], most["security_id"], most["revision_micro"]),
                         (12, "CUSIP.704326107", -451240452))
        self.assertEqual((most["locked_filled"], most["restated_filled"]), (-117, 0))
        self.assertEqual((most["gross_sale_flow_micro"], most["quantity_mark_micro"],
                          most["fee_effect_micro"]), (-9065160000, 8611200000, 2719548))
        self.assertEqual(Counter(r["fee_opposes"] for r in rows), {"YES": 41, "NO": 16})
        for row in rows:
            book, tick = row["model"], row["tick"]
            previous = self.ledger[book, "RESTATED", "PLAN_CLOSE", tick - 1]["nav_micro"]
            current = self.ledger[book, "RESTATED", "PLAN_CLOSE", tick]["nav_micro"]
            self.assertEqual(current - previous, row["restated_step_micro"])
            self.assertEqual(row["revision_micro"],
                             row["gross_buy_flow_micro"] + row["gross_sale_flow_micro"]
                             + row["quantity_mark_micro"] + row["fee_effect_micro"])

    def test_run_repeats_bytes_and_scope(self):
        with TemporaryDirectory() as work:
            fresh = Path(work) / "out"
            self.assertEqual(run(ROOT, fresh), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in fresh.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in fresh.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["strict"], status["event_completeness"],
                              status["cash_available"]), ("PASS", "STOP", "UNKNOWN", "UNKNOWN"))
            picture = ElementTree.parse(fresh / "nav_versions.svg").getroot()
            labels = {"".join(e.itertext()) for e in picture if e.tag.endswith("}text")}
            self.assertTrue({"102 208,38", "98 561,33", "19"} <= labels)

    def test_changed_input_stops_with_artifact(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            changed = root / INPUTS[0]
            changed.parent.mkdir(parents=True)
            changed.write_bytes((ROOT / INPUTS[0]).read_bytes() + b"\n")
            fresh = root / "out"
            self.assertEqual(run(root, fresh), 2)
            self.assertEqual({p.name for p in fresh.iterdir()}, {"status.json", "output.sha256"})
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["market_execution"]), ("STOP", "UNKNOWN"))
            self.assertIn("Хеш входа не совпал", status["reason"])


if __name__ == "__main__":
    unittest.main()
