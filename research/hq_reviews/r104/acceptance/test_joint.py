"""Проверки на границах модулей и на сохраненных примерах ролей"""

import importlib.util
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "joint", Path(__file__).with_name("joint.py")
)
joint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(joint)
d = joint.d


def cli(*args):
    out = StringIO()
    with patch.object(sys, "argv", ["demo", *args]), redirect_stdout(out):
        d.main()
    return out.getvalue()


class JointTest(unittest.TestCase):
    def setUp(self):
        self.signal = next(d.rows("MOVING", "signal"))
        self.later = next(d.rows("MOVING", "later"))
        self.state = d.initial(self.signal)
        self.ticket = d.plan(self.state, self.signal, "H", "MOVING")

    def test_isolated_signal(self):
        original = d.rows

        def isolated(mode, part):
            if part != "signal":
                raise AssertionError("открыта таблица исходов")
            return original(mode, part)

        with patch.object(d, "rows", isolated):
            text = cli(
                "--at-signal",
                "--cash-usd",
                "90000",
                "--positions",
                "1000",
                "0",
                "--plan-only",
            )
        self.assertIn("подано -273", text)
        self.assertNotIn("исполнено", text)

    def test_quote_boundary(self):
        before = d.account.save_state(self.state)
        orders = self.ticket["package"].copy()
        for price, qty in ((1001, 1000), (1002, 0)):
            new, info = d.post(
                self.ticket, dict(self.later, price_a=price, price_b=None)
            )
            self.assertEqual(new["old"], (qty, 0))
            self.assertEqual(info["fee"], 3 * price * qty)
            self.assertEqual(self.ticket["package"], orders)
        self.assertEqual(before, d.account.save_state(self.state))

    def test_no_execution(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            d.post(self.ticket, dict(self.later, price_a=None))
        self.assertEqual(self.ticket["package"]["submitted"], (1000, 0))

    def test_missing_held_close(self):
        new, info = d.post(self.ticket, dict(self.later, close_a=None))
        self.assertEqual((new["old"], new["cash"]), ((1000, 0), 89_997_000_000))
        self.assertEqual(
            (info["status"], info["nav_after"], info["revaluation"]),
            ("UNKNOWN", None, None),
        )
        signal = list(d.rows("MOVING", "signal"))[1]
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            d.plan(
                d.account.load_state(d.account.save_state(new)), signal, "H", "MOVING"
            )
        _, ok = d.post(self.ticket, dict(self.later, close_b=None))
        self.assertEqual(ok["nav_after"], 100_167_000_000)

    def test_credit_is_not_cash(self):
        state = dict(self.state, cash=20_000_000, claims={"1996-12/B": 422_880_000})
        for mode, quantity in (("DELAY", 1), ("MOVING", 4)):
            ticket = d.plan(state, self.signal, "H", mode)
            self.assertEqual(ticket["target"], (4, 0))
            self.assertEqual(ticket["package"]["submitted"], (quantity, 0))
            self.assertEqual(ticket["nav_before"], 442_880_000)
        with self.assertRaisesRegex(ValueError, "STOP"):
            key = "1996-12/B"
            d.rights.release(state["cash"], state["claims"], (key, key))

    def test_sale_and_claim(self):
        state = dict(self.state, old=(10, 0), cash=0)
        t = d.plan(state, dict(self.signal, h="DU"), "H", "MOVING")
        self.assertEqual(t["package"]["submitted"], (-10, 0))
        new, info = d.post(t, dict(self.later, unit_a=100_000, unit_b=12_000))
        self.assertEqual(
            new["claims"], {"1997-01/S": 99_970_000, "1997-01/A": 1_000_000}
        )
        self.assertEqual((new["cash"], info["nav_after"]), (0, 100_970_000))
        self.assertEqual(
            d.plan(new, list(d.rows("MOVING", "signal"))[1], "H", "MOVING")["opening"],
            info["nav_after"],
        )

    def test_resume(self):
        with tempfile.TemporaryDirectory() as work:
            snap = str(Path(work) / "state.json")
            cli("--mode", "DELAY", "--month", "1997-12", "--save", snap)
            options = ("--mode", "DELAY", "--month", "1998-01")
            self.assertEqual(cli(*options, "--state", snap), cli(*options))
            with self.assertRaisesRegex(ValueError, "STOP signal/marks"):
                cli(*options, "--state", snap, "--mode", "FLAT")

    def test_plan_on_reference_states(self):
        signals = {r["month"]: r for r in d.rows("MOVING", "signal")}
        ref = joint.P / "results"
        seen = set()
        for model, filename, variant in (
            ("M", "baseline", False),
            ("M", "claim_sensitivity", True),
            ("K", "targets", None),
        ):
            folder = "astra" if model == "K" else "sol_1"
            for row in joint.records(ref / f"{folder}/output/{filename}.csv"):
                if not row.get("mode", "moving").startswith("moving"):
                    continue
                credit = row["mode"] == "moving_claim" if variant is None else variant
                signal = signals[row["month"]]
                state = d.initial(signal, 90_000_000_000, (1000, 0))
                if credit:
                    state["claims"][state["as_of"] + "/B"] = 422_880_000
                policy = row.get("model", model)
                t = d.plan(state, signal, policy, "DELAY")
                self.assertEqual(
                    t["target"], (int(row["target_a"]), int(row["target_b"]))
                )
                seen.add((policy, credit, row["month"]))
        self.assertEqual(len(seen), 1800)

    def test_money_tamper(self):
        state, info = d.post(self.ticket, self.later)
        with self.assertRaisesRegex(ValueError, "STOP"):
            joint.check(
                "MOVING",
                self.state,
                self.ticket,
                self.later,
                dict(state, cash=state["cash"] + 1),
                info,
            )

    def test_incomplete_preparation(self):
        with (
            patch.object(
                d.execution,
                "prepare",
                return_value={"submitted": (0, 0), "reserve": 0, "limits": (0, 0)},
            ),
            self.assertRaisesRegex(ValueError, "STOP package/priority"),
        ):
            d.plan(self.state, self.signal, "H", "MOVING")

    def test_buying_b_before_a(self):
        state = dict(self.state, cash=20_050_000, claims={"1996-12/B": 1_000_000_000})
        signal = dict(self.signal, h="UU")
        self.assertEqual(
            d.plan(state, signal, "H", "DELAY")["package"]["submitted"], (2, 0)
        )
        invalid = {"submitted": (0, 1), "limits": (0, 2002), "reserve": 20_026_006}
        with (
            patch.object(d.execution, "prepare", return_value=invalid),
            self.assertRaisesRegex(ValueError, "STOP package/priority"),
        ):
            d.plan(state, signal, "H", "DELAY")

    def test_outcome_file(self):
        header = "month,price_a,price_b,unit_a,unit_b,close_a,close_b\n"
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "outcome.csv"
            args = (
                "--at-signal",
                "--positions",
                "1000",
                "0",
                "--cash-usd",
                "90000",
                "--outcome",
                str(path),
            )
            path.write_text(header + "1997-03,1033,2061,0,0,1051,2087\n")
            self.assertIn("вне лимита", cli(*args))
            path.write_text(header + "1997-03,1033,,0,0,1051,2087\n")
            with self.assertRaisesRegex(ValueError, "UNKNOWN"):
                cli(*args)
            path.write_text(header + "1997-03,1033,2061,0,0,1051\n")
            with self.assertRaisesRegex(ValueError, "STOP"):
                cli(*args)

    def test_calendar_and_scope(self):
        rows = joint.archive()
        self.assertEqual(
            [(r["missing"], r["no_later"]) for r in rows],
            [(284, 55), (277, 55), (7, 0)],
        )

    def test_old_ledger_tamper(self):
        table = joint.records(joint.P.parent / "r103/acceptance/output/ledger.csv")
        with self.assertRaisesRegex(ValueError, "STOP.*fee"):
            joint.compare_flat([dict(table[0], fee=0), *table[1:]], table)


if __name__ == "__main__":
    unittest.main()
