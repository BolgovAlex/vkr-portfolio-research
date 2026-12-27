"""Проверки на искусственной ленте без чтения мартовских цен"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import march as m
import common as c


def start():
    return dict(cash=2_000_000, unsettled=0, stock={"X": 1}, marks={"X": 100},
                orders={"X": (-1, 100, True), "Y": (1, 100, False)},
                dues={("X", "2020-02-10"): ("2020-03-01", 100_000)}, nav=3_100_000)


def ex():
    return dict(security_id="X", event_type="dividends", cash_failure="False", basis_failure="False",
                usability="CONDITIONAL", scheduled_date="2020-03-30", cash_per_share_usd="0.5",
                source_status="cash_amount_and_payable_supported")


def price():
    return dict(security_id="X", date=c.OPEN, source_rows="1",
                source_status="conditional_nominal_vendor_close", share_factor_from_anchor="1",
                cash_failure="false", basis_failure="false", unit="USD", admissible="OK",
                admissible_close_usd="1", source_close_usd="1", reason="")


class Tests(unittest.TestCase):
    def execute(self, a, quotes=None, events=None):
        return m.step("H", c.OPEN, a, quotes or {"X":100, "Y":100}, events or [], "2020-03-05")

    def test_pretrade(self):
        a, rows = self.execute(start(), events=[ex()])
        self.assertEqual(a["stock"], {"Y":1})
        self.assertEqual(a["dues"], {("X", c.OPEN): ("2020-03-30", 500000)})
        self.assertEqual((a["cash"], a["unsettled"], a["nav"]), (1099700,999700,3599400))
        self.assertEqual([x[-2] for x in rows["events"]], ["EARN", "PAY_AFTER_TRADE"])

    def test_unavailable(self):
        a = start()
        a.update(cash=1000299, nav=2100299)
        with self.assertRaisesRegex(c.Stop, "BUDGET"):
            self.execute(a)
        a.update(cash=1000300, nav=2100300)
        self.assertEqual(self.execute(a)[0]["cash"], 100000)

    def test_declined(self):
        a, rows = self.execute(start(), {"X":99, "Y":101})
        self.assertEqual(a["stock"], {"X":1})
        self.assertEqual(a["nav"], 3090000)
        self.assertEqual([r[7] for r in rows["fills"]], [0,0])

    def test_t2(self):
        a, _ = self.execute(start())
        for d in ("2020-03-03", "2020-03-04", "2020-03-05"):
            a, rows = m.step("H", d, a, {"Y":100}, [], "2020-03-05")
            self.assertEqual(rows["events"], [])
            self.assertEqual(a["unsettled"], 999700 if d < "2020-03-05" else 0)
            self.assertEqual(a["nav"], 3099400)

    def test_unknown_event(self):
        r = dict(ex(), cash_failure="True", usability="UNKNOWN")
        with self.assertRaisesRegex(c.Stop, "UNKNOWN_ENTITLEMENT"):
            self.execute(start(), events=[r])
        _, rows = self.execute(start(), events=[dict(r, security_id="Y")])
        self.assertEqual(rows["events"][0][-1], "UNKNOWN")

    def test_zero_and_duplicate(self):
        r = dict(ex(), security_id="Y")
        a, _ = self.execute(start(), events=[r])
        self.assertEqual(a["dues"]["Y",c.OPEN][1], 0)
        with self.assertRaisesRegex(c.Stop, "UNKNOWN_ACTION"):
            self.execute(start(), events=[r,r])

    def test_unknown_price(self):
        self.assertEqual(m.quote(price()), 100)
        for k, v in (("unit","RUB"), ("admissible","UNKNOWN"), ("source_rows","0"),
                     ("source_close_usd","1.001"), ("basis_failure","true"), ("cash_failure","true")):
            with self.assertRaises(c.Stop):
                m.quote(dict(price(), **{k:v}))

    def test_closed_attempt(self):
        for day in (c.SIGNAL, c.OPEN, c.END):
            with self.assertRaisesRegex(c.Stop, "NO_RESUME"):
                m.replayable(dict(trial=m.TRIAL, result="STOP", last_complete=day))

    def test_published(self):
        with patch.object(m, "git", return_value="b"*40 + "\t" + m.REF), patch.object(m.subprocess, "run") as call:
            call.return_value.returncode = 1
            with self.assertRaisesRegex(c.Stop, "NO_PUBLISHED_RECORD"):
                m.published("a"*40)
            call.return_value.returncode = 0
            m.published("a"*40)
            m.published("b"*40)

    def test_checkpoint(self):
        a = start()
        a["required"] = ["X"]
        out = {}
        m.checkpoint({"H":a}, out)
        self.assertEqual(out["unfilled_exits"]["H"], {"X":1})
        self.assertEqual(len(out["open_rights"]["H"]), 1)
        b = self.execute(a)[0]
        m.checkpoint({"H":b}, out)
        self.assertEqual(out["unfilled_exits"]["H"], {})
        self.assertEqual(out["open_rights"]["H"], [])

    def test_census(self):
        grid = dict(signal=c.SIGNAL, security_id="X", date=c.OPEN)
        days = [c.OPEN,"2020-03-03","2020-03-04","2020-03-05"]
        data = {"terra_a/closes.csv":[dict(grid,date=d) for d in days],
                "terra_a/execution.csv":[grid],
                "terra_b/final/coverage.csv":[dict(grid,date=d,event_rows="0",source_observation="NO_SOURCE_ROW") for d in days],
                "terra_b/final/events.csv":[grid]}
        with patch.object(m,"section",side_effect=lambda p:data.get(p,[])):
            with self.assertRaisesRegex(c.Stop,"REGISTER"):
                m.tape(days,["X"])
            data["terra_b/final/coverage.csv"].pop()
            with self.assertRaisesRegex(c.Stop,"COVERAGE"):
                m.tape(days,["X"])


if __name__ == "__main__":
    unittest.main()
