"""Совместные проверки переходов и интерфейса по TEST"""

import importlib.util
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from io import StringIO
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "joint", Path(__file__).with_name("joint.py")
)
joint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(joint)
d = joint.d


def invoke(*args):
    out = StringIO()
    with patch.object(sys, "argv", ["demo", *args]), redirect_stdout(out):
        d.main()
    return out.getvalue()


def start(n, mode="NEXT"):
    state = d.tape.initial()
    for t in range(n):
        ticket = d.plan(state, d.tape.signal(t), "H", mode)
        state, _ = d.post(ticket, d.tape.outcome(t))
    return state


class JointTest(unittest.TestCase):
    def test_formula(self):
        for model in d.MODELS:
            ticket = d.plan(d.tape.initial(), d.tape.signal(0), model, "NEXT")
            unit = Fraction(17, 200) if model == "M" else Fraction(1250, 12503)
            self.assertEqual(len(ticket["target"]), 8)
            for k, quantity in ticket["target"].items():
                self.assertEqual(
                    quantity, unit * joint.BASE // (d.CENT * ticket["marks"][k])
                )
            joint.continuous(ticket)

    def test_aggregate_is_separate(self):
        shares = {k: 9 for k in d.tape.KEYS[:9]}
        state = {
            "step": 0,
            "cash": 19_000_000,
            "old": shares,
            "marks": dict.fromkeys(shares, 100),
            "claims": {},
        }
        r = d.account.exposure(state)
        self.assertEqual((r["slack80"], r["slack10"]), (-10_000_000, 10_000_000))

    def test_no_outcome_on_signal(self):
        with patch.object(d.tape, "outcome", side_effect=AssertionError):
            text = invoke(
                "--step",
                "3",
                "--cash-usd",
                "20000.05",
                "--position",
                "T005=21",
                "--at-signal",
                "--plan-only",
            )
        self.assertIn("выбытие", text)
        self.assertNotIn("Итог", text)

    def test_exit_and_retry(self):
        before = start(3)
        signal = d.tape.signal(3)
        t = d.plan(before, signal, "H", "NEXT")
        self.assertNotIn("T005", signal["active"])
        self.assertEqual(t["package"]["orders"]["T005"], (-961, 1086))
        state, info = d.post(t, d.tape.outcome(3))
        self.assertEqual(state["old"]["T005"], 961)
        self.assertNotIn("T005", info["sales"])
        again = d.plan(state, d.tape.signal(4), "H", "NEXT")
        state, _ = d.post(again, d.tape.outcome(4))
        self.assertNotIn("T005", state["old"])
        self.assertEqual(state["claims"]["004/S/T005"], 961 * 1105 * 9997)

    def test_delayed_payment(self):
        a, b = (d.plan(start(3, mode), d.tape.signal(3), "H", mode) for mode in d.MODES)
        self.assertEqual((a["nav_before"], a["target"]), (b["nav_before"], b["target"]))
        self.assertEqual(a["opening"] - b["opening"], 92_610_000)
        self.assertEqual(
            (a["package"]["orders"]["T013"][0], b["package"]["orders"]["T013"][0]),
            (639, 633),
        )

    def test_missing(self):
        t = d.plan(start(3), d.tape.signal(3), "H", "NEXT")
        later = d.tape.outcome(3)
        later["prices"].pop("T005")
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            d.post(t, later)
        later = d.tape.outcome(3)
        later["close"]["T005"] = None
        state, info = d.post(t, later)
        self.assertEqual(
            (info["status"], info["nav_after"], state["old"]["T005"]),
            ("UNKNOWN", None, 961),
        )
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            d.plan(state, d.tape.signal(4), "H", "NEXT")

    def test_key_order(self):
        a = start(3)
        s = d.tape.signal(3)
        first = d.plan(a, s, "H", "NEXT")
        reverse = dict(
            s,
            h=s["h"][::-1],
            active=s["active"][::-1],
            marks=dict(reversed(s["marks"].items())),
        )
        second = d.plan(
            dict(a, old=dict(reversed(a["old"].items()))), reverse, "H", "NEXT"
        )
        self.assertEqual(first["package"], second["package"])

    def test_no_proceeds_in_budget(self):
        s = d.tape.signal(0)
        t = d.plan(d.custom(s, "0", ["T599=900"]), s, "M", "NEXT")
        self.assertEqual(set(t["package"]["orders"]), {"T599"})
        self.assertEqual(t["package"]["reserve"], 0)

    def test_resume(self):
        opts = ("--model", "B", "--mode", "EVEN")
        with tempfile.TemporaryDirectory() as work:
            path = str(Path(work) / "snapshot.json")
            invoke(*opts, "--step", "299", "--save", path)
            self.assertEqual(
                invoke(*opts, "--step", "300", "--state", path),
                invoke(*opts, "--step", "300"),
            )

    def test_outcome_input(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "outcome.csv"
            path.write_text("step,key,price,unit,close\n0,T599,8500,100,8400\n")
            text = invoke(
                "--step",
                "0",
                "--cash-usd",
                "0",
                "--position",
                "T599=1",
                "--outcome",
                str(path),
            )
            self.assertIn("начислено 0,000100", text)
            path.write_text("step,key,price,unit,close\n0,T599,,100,8400\n")
            with self.assertRaisesRegex(ValueError, "UNKNOWN"):
                invoke(
                    "--step",
                    "0",
                    "--cash-usd",
                    "0",
                    "--position",
                    "T599=1",
                    "--outcome",
                    str(path),
                )

    def test_resume_after_rejected_exit(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "row.csv"
            for close in (8400, 7042):
                snapshot = str(Path(work) / f"{close}.json")
                path.write_text(f"step,key,price,unit,close\n0,T599,1,100,{close}\n")
                text = invoke(
                    "--step",
                    "0",
                    "--cash-usd",
                    "0",
                    "--position",
                    "T599=1",
                    "--outcome",
                    str(path),
                    "--save",
                    snapshot,
                )
                self.assertIn("следующего сигнала TEST", text)
                args = ("--step", "1", "--state", snapshot, "--plan-only")
                if close == 8400:
                    with self.assertRaisesRegex(ValueError, "STOP signal/marks/T599"):
                        invoke(*args)
                else:
                    self.assertIn("T599", invoke(*args))

    def test_incident_controls(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            d.decode('{"cash":0,"cash":1,"step":1}')
        with self.assertRaisesRegex(ValueError, "position"):
            d.custom(d.tape.signal(1), "0", ["T006=10", "T006=10"])

    def test_archive_boundary(self):
        first, *_, last = joint.coverage()
        self.assertEqual(
            (
                first["pairs"],
                first["h60"] - first["pair_h60"],
                first["no_close"] - first["pair_no_close"],
            ),
            (299, 405, 1),
        )
        self.assertEqual((last["known_months"], last["pairs"]), (562, 561))


if __name__ == "__main__":
    unittest.main()
