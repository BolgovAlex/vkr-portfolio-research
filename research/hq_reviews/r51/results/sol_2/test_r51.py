from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ledger import DataError, START_NAV, bridge, compare_deals, decompose, read_positions, read_rights
from run import INPUTS, load_inputs, run


ROOT = HERE.parents[4]


class DecompositionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = load_inputs(ROOT)
        cls.levels, cls.deals = decompose(*cls.tables)
        cls.gaps = bridge(cls.levels)

    def test_closed_nav_and_variants(self):
        expected = {
            "H": (94342472696, 98050420528, 96247122347),
            "B": (96564246238, 98341371724, 98539326018),
            "M": (94406610785, 98100321772, 96308984605),
        }
        for book, values in expected.items():
            with self.subTest(book=book):
                rows = [r for r in self.levels if r["model"] == book]
                self.assertEqual(tuple(r["w_micro"] for r in rows), values)
                for row in rows:
                    self.assertEqual(row["w_micro"],
                                     row["v_micro"] - row["second_fee_micro"]
                                     + row["price_pnl_micro"] + row["new_rights_micro"])
        self.assertEqual(Counter(row["action"] for row in self.deals),
                         {"EXIT_SELL": 10, "ACTIVE_SELL": 4, "BUY": 20})

    def test_wealth_before_second_package(self):
        for row in self.levels:
            self.assertEqual(row["start_nav_micro"], START_NAV)
            self.assertEqual(row["start_nav_micro"] - row["first_fee_micro"]
                             + row["jan_price_pnl_micro"] + row["jan_non_equity_pnl_micro"],
                             row["jan31_nav_micro"])
            self.assertEqual(row["v_micro"], row["jan31_nav_micro"] + row["jan31_to_v_micro"])
        b = next(row for row in self.levels if row["model"] == "B" and row["variant"] == "FULL")
        self.assertEqual((b["jan31_nav_micro"], b["jan31_to_v_micro"], b["v_micro"],
                          b["second_fee_micro"]),
                         (102665936238, 175570000, 102841506238, 21320220))

    def test_rights_cutoff_and_no_double_count(self):
        rates, old, paid = read_rights(self.tables[3], read_positions(self.tables[0]))
        self.assertEqual(rates["CUSIP.704326107"], 0)
        self.assertEqual(old["H"], 71920000)
        self.assertEqual(paid["H"], 71920000)
        self.assertEqual(rates["CUSIP.539830109"], 2400000)
        h = [row for row in self.levels if row["model"] == "H"]
        self.assertEqual([row["new_rights_micro"] for row in h],
                         [179685000, 57720000, 86300000])

    def test_pair_bridges_and_nonlinear_log_change(self):
        self.assertEqual([r["pair"] for r in self.gaps], ["B-H", "H-M", "B-M"])
        for row in self.gaps:
            old, exit_delta, exit_, active_delta, full = (
                Decimal(row[f"{kind}_usd"]) for kind in
                ("old", "exit_change", "exit", "active_change", "full")
            )
            self.assertEqual(old + exit_delta, exit_)
            self.assertEqual(exit_ + active_delta, full)
        bm = self.gaps[2]
        self.assertEqual([bm[k] for k in ("old_usd", "exit_change_usd", "active_change_usd", "full_usd")],
                         ["2157.635453", "-1916.585501", "1989.291461", "2230.341413"])
        self.assertEqual([bm[k] for k in ("old_log_bp", "exit_change_log_bp",
                                         "active_change_log_bp", "package_change_log_bp")],
                         [Decimal(x) for x in ("225.974507", "-201.432867", "204.399408", "2.966541")])

    def test_pair_deals_keep_positions_separate(self):
        issues, drivers = compare_deals(self.deals, self.gaps)
        lmt = next(row for row in issues if row["pair"] == "H-M" and row["symbol"] == "LMT")
        self.assertEqual((lmt["left_change"], lmt["right_change"]), (-25, -25))
        self.assertEqual(lmt["left_net_effect_micro"], 1286571050)
        self.assertEqual(lmt["right_net_effect_micro"], 1286571050)
        self.assertEqual(lmt["package_effect_micro"], 0)
        extremes = {(r["pair"], r["step"], r["bound"]): r for r in drivers}
        high = extremes["B-M", "ACTIVE", "MAX_POS"]
        low = extremes["B-M", "ACTIVE", "MIN_NEG"]
        self.assertEqual((high["model"], high["symbol"], high["pair_effect_micro"]),
                         ("B", "D", 803309760))
        self.assertEqual((low["model"], low["symbol"], low["pair_effect_micro"]),
                         ("B", "DTE", -642353886))

    def test_inconsistent_rows_stop_decomposition(self):
        positions, panel, trades, rights = self.tables
        changed = [dict(row) for row in positions]
        changed[0]["close_0228_cents"] = str(int(changed[0]["close_0228_cents"]) + 1)
        with self.assertRaisesRegex(DataError, "Общие отметки"):
            decompose(changed, panel, trades, rights)
        with self.assertRaisesRegex(DataError, "Дубликат ключа"):
            decompose(positions + positions[:1], panel, trades, rights)
        with self.assertRaisesRegex(DataError, "Ключи сделок"):
            decompose(positions, panel, trades[:-1], rights)
        broken_rights = [dict(row) for row in rights]
        row = next(r for r in broken_rights if r["entry"] == "NEW_IN_WINDOW")
        row["origin"] = "2020-02-03"
        with self.assertRaisesRegex(DataError, "Дата права"):
            decompose(positions, panel, trades, broken_rights)

    def test_run_reproduces_bytes_and_preserves_admission(self):
        with TemporaryDirectory() as work:
            fresh = Path(work) / "out"
            self.assertEqual(run(ROOT, fresh), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in fresh.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in fresh.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["strict_transition_2020_03_02"],
                              status["actual_credit"], status["annual_risk"]),
                             ("PASS", "STOP", "UNKNOWN", "UNKNOWN"))
            figure = ElementTree.parse(fresh / "gap_waterfall.svg").getroot()
            labels = {"".join(element.itertext()) for element in figure
                      if element.tag.endswith("}text")}
            self.assertTrue({"0", "+14,24", "-11,96", "+2 230,34"} <= labels)

    def test_modified_input_stops_with_artifact(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            changed = root / INPUTS[0]
            changed.parent.mkdir(parents=True)
            changed.write_bytes((ROOT / INPUTS[0]).read_bytes() + b"\n")
            out = root / "out"
            self.assertEqual(run(root, out), 2)
            self.assertEqual({p.name for p in out.iterdir()}, {"status.json", "output.sha256"})
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["calculation"], "STOP")
            self.assertIn("Хеш входа не совпал", status["reason"])


if __name__ == "__main__":
    unittest.main()
