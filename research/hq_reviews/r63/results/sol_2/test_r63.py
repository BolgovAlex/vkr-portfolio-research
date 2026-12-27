from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from adapter import digest, verify_journal, walk
from run import run
from synthetic import A, B, EXIT, START, DAYS, Fixture, event, reseal, simulate, windows


class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.short = windows((2, 2, 4))
        cls.er, cls.et = simulate("E", cls.short)
        cls.cr, cls.ct = simulate("C", cls.short)

    def test_complete_two_independent_calendars(self):
        plan = windows()
        original = deepcopy(plan)
        cash, ct = simulate("C", plan)
        equity, et = simulate("E", plan)
        self.assertEqual(plan, original)
        for result, toy in ((cash, ct), (equity, et)):
            self.assertEqual((result["status"], result["decisions"], result["transitions"]), ("OK", 12, 252))
            self.assertEqual(result["last_common"], DAYS[-1])
            self.assertEqual(len(toy.log), 264)
            self.assertEqual(toy.log[0]["request"]["account"]["cash_micro"], 100_000_000_000)
            self.assertEqual(toy.log[0]["request"]["account"]["stock"], {})
        self.assertNotEqual(cash["journal_sha256"], equity["journal_sha256"])
        self.assertEqual(equity["account"]["nav_micro"], 100_057_399_000)

    def test_cash_stays_flat_but_all_sessions_and_empty_packets_are_seen(self):
        self.assertEqual(self.cr["account"]["cash_micro"], 100_000_000_000)
        for row in self.ct.log:
            if row["kind"] == "decision":
                self.assertEqual(row["packet"]["orders"], [])
                self.assertEqual(row["packet"]["reserve_micro"], 0)
                self.assertEqual(row["packet"]["evidence"]["capital_ratio"], "1")
            else:
                self.assertEqual(row["response"]["market"]["prices_cents"], {})
                self.assertEqual(row["response"]["advance"]["account"]["nav_micro"], 100_000_000_000)
        income = event(self.ct, "session", self.ct.execution[1])["response"]["income"]
        self.assertEqual(income["earned"][0]["amount_micro"], 0)
        self.assertEqual(income["paid"], income["earned"])

    def test_own_second_account_repurchase_refusal_and_payment(self):
        date = self.et.execution[1]
        decision = event(self.et, "decision", self.et.signals[1])
        self.assertEqual(decision["request"]["account"]["stock"], {A: 40, EXIT: 20})
        self.assertEqual(decision["packet"]["reserve_micro"], 1_575_472_500)
        today = event(self.et, "session", date)
        market, advance = today["response"]["market"], today["response"]["advance"]
        fills = {row["security_id"]: row for row in market["fills"]}
        self.assertEqual(fills[A]["filled"], 5)
        self.assertEqual((fills[B]["filled"], fills[B]["fee_micro"]), (0, 0))
        self.assertEqual(advance["account"]["stock"], {A: 45, EXIT: 20})
        self.assertEqual((advance["earned_micro"], advance["paid_micro"]), (20_000_000, 20_000_000))
        self.assertEqual(advance["account"]["rights"], [])

    def test_stock_exit_preserves_its_net_proceeds_until_open(self):
        day = self.et.execution[2]
        sold = event(self.et, "session", day)["response"]["advance"]["account"]
        at_t2 = event(self.et, "session", DAYS[DAYS.index(day)+2])["response"]["advance"]["account"]
        released = event(self.et, "session", DAYS[DAYS.index(day)+3])["response"]["advance"]["account"]
        self.assertNotIn(EXIT, sold["stock"])
        self.assertEqual(sold["stock"], {A: 45, B: 10})
        self.assertEqual(sold["unsettled"][0]["amount_micro"], 1_559_532_000)
        self.assertEqual(sold["unsettled"], at_t2["unsettled"])
        self.assertEqual(released["unsettled"], [])
        self.assertEqual(released["cash_micro"] - at_t2["cash_micro"], 1_559_532_000)
        self.assertEqual({row["nav_micro"] for row in (sold, at_t2, released)}, {100_057_399_000})

    def test_pending_sale_remains_pending_at_short_end(self):
        result, _ = simulate("E", windows((2, 2, 2)))
        self.assertEqual(result["status"], "OK")
        sale, = result["account"]["unsettled"]
        self.assertLess(result["last_common"], sale["release"])
        self.assertEqual(sale["amount_micro"], 1_559_532_000)

    def test_future_price_change_does_not_change_saved_first_packet(self):
        alternative, at = simulate("E", self.short, "future_price")
        self.assertEqual(self.et.log[0], at.log[0])
        self.assertEqual(self.et.log[0]["packet_sha256"], at.log[0]["packet_sha256"])
        self.assertEqual(alternative["account"]["nav_micro"] - self.er["account"]["nav_micro"], -400_120)
        self.assertNotEqual(self.er["journal_sha256"], alternative["journal_sha256"])
        wrong_tip = verify_journal("E", self.short, at.log, self.er["journal_sha256"])
        self.assertEqual(wrong_tip["issues"][0]["key"], "journal/tip")


class StopsTests(unittest.TestCase):
    def setUp(self):
        self.plan = windows((2, 2, 4))

    def test_required_exit_refusal_saves_the_day_then_stops(self):
        result, toy = simulate("E", self.plan, "required_exit")
        day = toy.execution[2]
        self.assertEqual((result["status"], result["last_common"]), ("STOP", day))
        self.assertEqual(result["account"]["stock"][EXIT], 20)
        self.assertEqual(result["account"]["unsettled"], [])
        self.assertEqual(toy.calls[-1], ("session", day))
        self.assertEqual(toy.log[-1]["phase"], "continuation")
        self.assertEqual(toy.log[-2]["kind"], "session")
        fill = next(r for r in toy.log[-2]["response"]["market"]["fills"] if r["security_id"] == EXIT)
        self.assertEqual((fill["price_cents"], fill["filled"]), (7_599, 0))
        self.assertEqual(result["issues"][0]["key"], f"E/{day}/unfilled_exits/{EXIT}")

    def test_missing_held_price_and_incomplete_cash_day_keep_previous_close(self):
        for model, fault, key in (("E", "price_gap", "session/prices_cents/SYN.X"), ("C", "incomplete", "income")):
            with self.subTest(fault=fault):
                result, toy = simulate(model, self.plan, fault)
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertEqual(result["last_common"], DAYS[DAYS.index(toy.gap_day) - 1])
                self.assertEqual(result["issues"][0]["key"], f"{model}/{toy.gap_day}/{key}")
                self.assertEqual(toy.calls[-1], ("session", toy.gap_day))
                self.assertEqual(toy.log[-2]["kind"], "session")

    def test_rejects_removal_of_submitted_and_filled_order_in_handler(self):
        result, toy = simulate("E", self.plan, "delete_order_and_fill")
        self.assertEqual((result["status"], result["last_common"]), ("STOP", START))
        self.assertTrue(result["issues"][0]["key"].endswith("/session/request"))
        self.assertEqual(len(toy.log[0]["packet"]["orders"]), 2)
        self.assertEqual(toy.log[-1]["response"]["market"]["fills"], [])
        self.assertEqual(toy.log[-1]["request"]["orders"], toy.log[0]["packet"]["orders"])

    def test_missing_mandatory_sale_in_packet_stops_before_quote(self):
        result, toy = simulate("E", self.plan, "missing_exit_in_packet")
        self.assertEqual((result["status"], result["last_common"]), ("STOP", toy.signals[2]))
        self.assertEqual(toy.calls[-1], ("decision", toy.signals[2]))
        self.assertTrue(result["issues"][0]["key"].endswith("/decision/SYN.X"))

    def test_does_not_take_an_account_from_other_control(self):
        blocked, toy = simulate("C", self.plan, "foreign_account")
        self.assertEqual(blocked["status"], "STOP")
        self.assertEqual(blocked["account"]["model"], "C")
        self.assertTrue(blocked["issues"][0]["key"].endswith("/session/account"))
        self.assertEqual(toy.log[-1]["response"]["advance"]["account"]["model"], "E")

    def test_cash_policy_cannot_use_an_equity_packet(self):
        _, et = simulate("E", self.plan)
        cash = Fixture("C", self.plan)
        result = walk("C", self.plan, lambda req: et.log[0]["response"], cash.session, cash.save)
        self.assertEqual((result["status"], result["decisions"], result["transitions"]), ("STOP", 0, 0))
        self.assertTrue(result["issues"][0]["key"].endswith("/decision/targets"))
        self.assertEqual(cash.calls, [])

    def test_failed_ticket_save_never_allows_price_request(self):
        toy = Fixture("E", self.plan)

        def saver(row):
            if row["kind"] == "decision":
                raise OSError("Искусственный журнал недоступен")
            toy.save(row)

        result = walk("E", self.plan, toy.decision, toy.session, saver)
        self.assertEqual((result["status"], result["decisions"], result["transitions"]), ("STOP", 0, 0))
        self.assertEqual(toy.calls, [("decision", START)])
        self.assertEqual(toy.log[0]["kind"], "stop")
        self.assertEqual(verify_journal("E", self.plan, toy.log, result["journal_sha256"])["walk_status"], "STOP")

    def test_window_gap_and_forbidden_account_override(self):
        for issue in ("gap", "initial"):
            altered = deepcopy(self.plan)
            if issue == "gap":
                altered[1]["signal"] = altered[0]["signal"]
            else:
                altered[0]["account"] = {"model": "C"}
            called, log = [], []
            result = walk("E", altered, called.append, called.append, log.append)
            self.assertEqual((result["status"], result["account"]), ("STOP", None))
            self.assertEqual(called, [])


class JournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = windows((2, 2, 4))
        cls.result, cls.toy = simulate("E", cls.plan)

    def test_binding_each_request_to_a_saved_packet_and_previous_account(self):
        for record in self.toy.log[1:]:
            i = record["sequence"] - 2
            previous = self.toy.log[i]
            self.assertEqual(record["previous_sha256"], previous["sha256"])
            if previous["kind"] == "decision":
                self.assertEqual(record["request"]["orders"], previous["packet"]["orders"])
            if previous["kind"] == "session":
                self.assertEqual(record["request"]["account"], previous["response"]["advance"]["account"])
        wrong_model = verify_journal("C", self.plan, self.toy.log, self.result["journal_sha256"])
        self.assertEqual((wrong_model["status"], wrong_model["issues"][0]["key"]), ("STOP", "journal/1"))

    def test_deleted_submission_and_fill_in_resealed_journal_are_detected(self):
        log = deepcopy(self.toy.log)
        for packet in (log[0]["packet"], log[0]["response"]):
            removed = next(o for o in packet["orders"] if o["security_id"] == A)
            packet["orders"].remove(removed)
            packet["reserve_micro"] -= removed["change"] * removed["limit_cents"] * 10_003
        log[0]["packet_sha256"] = digest(log[0]["packet"])
        log[1]["request"]["orders"] = deepcopy(log[0]["packet"]["orders"])
        log[1]["response"]["market"]["fills"] = [r for r in log[1]["response"]["market"]["fills"] if r["security_id"] != A]
        proof = verify_journal("E", self.plan, log, reseal(log))
        self.assertEqual((proof["status"], proof["last_common"]), ("STOP", START))
        self.assertEqual(proof["issues"][0]["key"], "journal/2/cash_micro")

    def test_truncation_even_with_a_shorter_digest_is_incomplete(self):
        records = self.toy.log[:-1]
        proof = verify_journal("E", self.plan, records, records[-1]["sha256"])
        self.assertEqual((proof["status"], proof["issues"][0]["key"]), ("UNKNOWN", "journal/end"))

    def test_forged_stop_date_fails_on_correctly_hashed_row(self):
        _, toy = simulate("E", self.plan, "price_gap")
        records = deepcopy(toy.log)
        records[-1]["date"] = self.plan[-1]["days"][-1]
        proof = verify_journal("E", self.plan, records, reseal(records))
        self.assertEqual(proof["status"], "STOP")
        self.assertEqual(proof["issues"][0]["key"], f"journal/{len(records)}")


class ReplayTests(unittest.TestCase):
    def test_byte_replay_and_unknown_missing_input(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            out = home / "repeat"
            self.assertEqual(run(ROOT, out), 0)
            self.assertEqual({p.name: p.read_bytes() for p in (HERE / "output").iterdir()},
                             {p.name: p.read_bytes() for p in out.iterdir()})
            state = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(state["new_optimizer_invocations"], 0)
            self.assertEqual(state["new_market_walks"], 0)
            missing = home / "missing"
            self.assertEqual(run(home, missing), 2)
            self.assertEqual(json.loads((missing / "status.json").read_text(encoding="utf-8"))["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
