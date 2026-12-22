"""Адресные пробы передачи, включая ранее возникшие суммы в обеих очередях"""
from dataclasses import replace
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import transfer as hub
from research.hq_reviews.r28.results.sol_2 import cases


class Transfers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        grid = hub.inputs.grid(hub.ROOT)
        calendar = cases.past_calendar(hub.ROOT, grid)
        ledger = hub.ledger
        w = grid.window("2020-02-28","H",ledger.ON)
        right = ledger.Right(cases.OLD_SID,"2020-02-25","2020-03-04",ledger.money("1.23"))
        sell, signal = "2020-02-27", "2020-02-26"
        due = calendar.rule(sell)
        sale = ledger.Sale(cases.OLD_SID,signal,sell,due.due,due.opening(w.mode),ledger.money("99.97"))
        initial = replace(ledger.initial(w.model,w.signal,w.mode,"100000",{hub.inputs.FE:7}),
                          queue=(sale,), rights=(right,), applied_orders=((signal,cases.OLD_SID),))
        mark, = [v for v in grid.marks[w.boundary] if v["security_id"] == hub.inputs.FE]
        cls.forecast = hub.index(hub.rows(hub.F/"results/astra/output/intake.csv"),hub.BOOK)["H",w.boundary]
        cls.control, = [r for r in hub.rows(hub.S/"windows.csv") if r["case"] == "nonempty_carry" and r["mode"] == w.mode]
        cls.result,_ = cases.invoke(w,calendar,initial,cases.anchor(w,right,"1.23"),
                    cases.quote_fixture(w,{hub.inputs.FE:mark["mark_usd"]},[]),
                    lambda day: cases.old_right_feed(w,day,right,"1.23"),
                    next_signal=hub.assembly.NextSignal(grid.signal_data(w.boundary),cls.forecast["forecast_sha256"]))

    def test_from_two_queues_to_kelly(self):
        h = self.result.handoff
        self.assertEqual(self.result.status,"PASS")
        self.assertEqual(h.binding_sha256,self.control["binding_sha256"])
        self.assertEqual(h.snapshot_sha256,self.control["snapshot_sha256"])
        self.assertEqual(hub.ledger.money(h.decision.state["settled_usd"]),hub.ledger.money("100101.20"))
        self.assertEqual(hub.ledger.money(h.decision.state["nav_usd"]),hub.ledger.money("100381.69"))
        with tempfile.TemporaryDirectory() as work:
            value = hub.stage(h.decision,h.inventory,self.control["inventory_sha256"],self.forecast,Path(work)/"H")
            self.assertEqual(value.inventory_sha256,h.inventory_sha256)

    def test_other_cash_same_position(self):
        h = self.result.handoff
        row = hub.index(hub.rows(hub.Z/"inputs/fixtures.csv"),hub.BOOK)["H","2020-03-31"]
        with self.assertRaises(hub.binding.Refusal):
            hub.binding.bind_decision(hub.ROOT,h.decision,h.inventory,row["inventory_sha256"])

    def test_stale_snapshot(self):
        h = self.result.handoff
        with self.assertRaisesRegex(ValueError, "handoff commitment"):
            hub.check_handoff(h,self.control["initial_snapshot_sha256"],self.control["binding_sha256"])


if __name__ == "__main__":
    unittest.main()
