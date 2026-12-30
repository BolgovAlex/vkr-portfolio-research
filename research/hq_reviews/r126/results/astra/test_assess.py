"""Авторские проверки без частных данных"""

import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r126 import feed
from r126.results.astra import run
from r126.results.astra.api import FIELDS, assess


DAY = "1991-11-29"
SESSIONS = feed.sessions(DAY)
FIRST = "1990-11-30"


def artificial():
    return {
        "day": DAY,
        "base": [dict(day=DAY, ticker="ZZ", values=dict.fromkeys(FIELDS, 0), observed=True)],
        "extra": [dict(day=DAY, ticker="ZZ", source="early", id="001",
                       ok64=True, ok253=True, values=dict.fromkeys(FIELDS))],
        "events": [],
        "early": [dict(ticker="ZZ", permno="001", source="kibot", symbol="AA",
                       first_session=FIRST, count=253, agrees=True)],
        "funds": [dict(ticker="ZZ", provider_ticker="BB", security_id="CUSIP:001",
                       first_session=FIRST, count=253)],
    }


class Assessment(unittest.TestCase):
    def setUp(self):
        self.frame = artificial()

    def status(self):
        return assess(self.frame, SESSIONS)["ZZ"]

    def test_exact_contract_zero_values_no_mutation(self):
        before = deepcopy(self.frame)
        row = self.status()
        self.assertEqual(self.frame, before)
        self.assertEqual(set(row), {"fields", "complete", "first_session", "early253", "fund253", "reason"})
        self.assertEqual(row["fields"], list(FIELDS))
        self.assertEqual(row["first_session"], FIRST)
        for key in ("complete", "early253", "fund253"):
            self.assertIs(row[key], True)
        row["fields"].clear()
        self.assertEqual(self.status()["fields"], list(FIELDS))

    def test_r124_rules_without_filling_from_witness(self):
        base, extra = self.frame["base"][0], self.frame["extra"][0]
        base["values"].update(momentum_252=None, relative_volume_20=None)
        extra["values"].update(momentum_252=0, relative_volume_20=0)
        row = self.status()
        self.assertIs(row["fund253"], True)
        self.assertIs(row["early253"], True)
        self.assertNotIn("momentum_252", row["fields"])
        self.assertIn("relative_volume_20", row["fields"])
        self.assertIs(row["complete"], False)
        extra["source"] = "verified"
        extra["ok253"] = False
        self.assertIs(self.status()["complete"], False)
        extra["ok253"] = True
        self.assertIs(self.status()["complete"], True)

    def test_insufficient_evidence_is_not_negative_evidence(self):
        for key in ("early", "funds"):
            self.frame[key] = []
        row = self.status()
        self.assertIs(row["complete"], True)
        self.assertIsNone(row["early253"])
        self.assertIsNone(row["fund253"])
        self.assertIn("NO_ROW", row["reason"])

    def test_same_id_and_same_series_for_agreement_and_count(self):
        r = self.frame["early"][0]
        r["agrees"] = None
        self.assertIsNone(self.status()["early253"])
        r["agrees"] = False
        self.frame["early"].append(dict(r, source="yahoo", count=252, agrees=True))
        self.assertIs(self.status()["early253"], False)
        self.assertIn("DISAGREEMENT", self.status()["reason"])
        self.frame["early"][1]["count"] = 253
        self.assertIs(self.status()["early253"], True)
        self.frame["early"].reverse()
        self.assertIs(self.status()["early253"], True)

    def test_missing_and_conflicting_permno(self):
        extra = self.frame["extra"]
        extra[0]["id"] = "1"
        self.assertIn("PERMNO_MISMATCH", self.status()["reason"])
        extra.append(dict(extra[0], source="verified", id="001"))
        self.assertIsNone(self.status()["early253"])
        extra[0]["id"] = "001"
        self.assertIs(self.status()["early253"], True)
        extra.clear()
        self.assertIsNone(self.status()["early253"])
        self.assertIs(self.status()["fund253"], True)

    def test_fund_literal_name_only_and_cross_ticker_collision(self):
        funds = self.frame["funds"]
        funds[0].update(ticker="ZZ-OLD", provider_ticker="ZZ")
        self.assertIsNone(self.status()["fund253"])
        funds.append(dict(funds[0], ticker="ZZ"))
        self.assertIn("REUSED_SECURITY_ID", self.status()["reason"])
        funds[0]["ticker"] = "ZZ"
        funds[0]["security_id"] = "CUSIP:002"
        self.assertIn("MULTIPLE_TICKER", self.status()["reason"])
        self.assertIs(self.status()["early253"], True)

    def test_short_rows_and_calendar(self):
        for key in ("early", "funds"):
            self.frame[key][0]["count"] = 252
        self.assertIs(self.status()["early253"], False)
        self.assertIs(self.status()["fund253"], False)
        row = assess(self.frame, SESSIONS[-252:])["ZZ"]
        self.assertIsNone(row["first_session"])
        self.assertIsNone(row["early253"])
        self.assertIn("SHORT_CALENDAR", row["reason"])
        self.assertTrue(row["complete"])
        self.assertEqual(assess(self.frame, SESSIONS[-253:])["ZZ"]["first_session"], FIRST)

    def test_impossible_keys_and_calendar(self):
        for calendar in ([], SESSIONS[:-1], SESSIONS + ["1991-12-02"],
                         SESSIONS + [DAY], [DAY, FIRST, DAY]):
            with self.subTest(calendar_length=len(calendar)), self.assertRaises(ValueError):
                assess(self.frame, calendar)
        for group, key, value in (("base", "day", "1991-12-31"), ("early", "count", True),
                                  ("funds", "count", 254), ("early", "agrees", 1),
                                  ("funds", "first_session", SESSIONS[-252]),
                                  ("early", "day", "1991-12-31"), ("extra", "id", 1)):
            frame = artificial()
            frame[group][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                assess(frame, SESSIONS)
        self.frame["base"].append(deepcopy(self.frame["base"][0]))
        with self.assertRaisesRegex(ValueError, "base"):
            self.status()

    def test_each_field_depth_and_dates(self):
        _, details, _, _ = run.snapshot(self.frame, SESSIONS)
        self.assertEqual([x["observations"] for x in details],
                         [22, 64, 127, 253, 22, 64, 252, 101, 21, 21, 64])
        self.assertEqual([x["start"] for x in details],
                         ["1991-10-30", "1991-08-30", "1991-06-03", FIRST, "1991-10-30",
                          "1991-08-30", "1990-12-03", "1991-07-10", "1991-10-31",
                          "1991-10-31", "1991-08-30"])
        for x in details:
            self.assertEqual(x["observations"], x["lag"] + 1)

    def test_combinations_of_missing_candle_fields(self):
        rows = self.frame["base"]
        for mask in range(1, 8):
            row = deepcopy(rows[0])
            row["ticker"] += str(mask)
            for i, key in enumerate(FIELDS[-3:]):
                if mask & (1 << i):
                    row["values"][key] = None
            rows.append(row)
        s, _, gaps, _ = run.snapshot(self.frame, SESSIONS)
        self.assertEqual((s["members"], s["close8"], s["all11"], s["lost"]), (8, 8, 1, 7))
        self.assertEqual(len(gaps), 8)
        self.assertEqual([r["rows"] for r in gaps], [1] * 8)


class Windows(unittest.TestCase):
    def setUp(self):
        self.history = [
            dict(day=d, first_session=feed.sessions(d)[-253], **dict.fromkeys(run.WINDOW_COUNTS, 1))
            for d in feed.dates(feed.FIRST)[-62:]
        ]

    def test_dates_and_end_exclusion(self):
        h = self.history
        h[-2]["all11"] = 0
        h[-1]["members"] = 3
        h[-1]["all11"] = 2
        w = run.window(h)
        self.assertEqual([w[k] for k in ("first", "first_end", "last", "last_end", "asof")],
                         [DAY, "1991-12-31", "1996-10-31", "1996-11-29", feed.FIRST])
        self.assertEqual((w["all11_starts"], w["all11_signal"], w["members_starts"]), (60, 2, 60))
        self.assertEqual(w["signal_first_session"], "1996-01-03")
        self.assertEqual(self.gate_pair(), (1, 0))

    def gate_pair(self):
        return tuple(r["passed"] for r in run.gates([run.window(self.history)]) if r["screen"] == "all11")

    def test_gap_in_middle_or_signal_blocks_admission(self):
        self.assertEqual(self.gate_pair(), (1, 1))
        for i in (0, 29, 59, 61):
            self.history[i]["all11"] = 0
            self.assertEqual(self.gate_pair(), (0, 0))
            self.history[i]["all11"] = 1

    def test_broken_month_sequence(self):
        with self.assertRaises(ValueError):
            run.window(self.history[1:])
        self.history[10]["day"] = self.history[9]["day"]
        with self.assertRaisesRegex(ValueError, "переход"):
            run.window(self.history)


if __name__ == "__main__":
    unittest.main()
