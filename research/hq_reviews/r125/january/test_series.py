import csv
import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report
import series as s

JAN = ("1991-12-31", "1992-01-31")


class TestMonth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.periods = s.sessions()
        cls.days = cls.periods[JAN]
        cls.files = s.inputs()
        cls.prices = cls.files["fnspid", "AAPL"]
        allowed = {d + "," for dates in cls.periods.values() for d in dates}
        with cls.prices.open() as stream:
            cls.rows = [next(stream).rstrip()] + [
                line.rstrip() for line in stream if line[:11] in allowed
            ]
        cls.jan = next(s.monthly({JAN: cls.days}))[2]

    def test_calendar(self):
        self.assertEqual(len(self.days), 23)
        self.assertEqual(len(self.periods["1992-01-31", "1992-02-28"]), 20)
        self.assertEqual((self.days[0], self.days[-1]), JAN)
        self.assertNotIn("1992-01-01", self.days)

    def test_first_pair(self):
        self.assertEqual(len(self.jan), 500)
        known = {
            t
            for t, v in self.jan.items()
            if any(v[k]["value"] is not None for k in s.NAMES)
        }
        self.assertEqual(known, {"AAPL", "JPM", "KO", "WBA"})
        self.assertEqual(self.jan["AAPL"]["s03"]["reason"], "NOT_21_SESSIONS")
        self.assertEqual(self.jan["AAPL"]["yahoo_long"]["reason"], "NO_FILE")
        self.assertEqual(self.jan["JPM"]["daily_comparison"]["sign"], "SAME")

    def test_decimal_all(self):
        checks = 0
        data = {}
        wanted = {d + "," for days in self.periods.values() for d in days}
        for (src, t), path in self.files.items():
            field = "adj close" if src == "fnspid" else "adjclose"
            with path.open() as stream:
                selected = [next(stream)] + [
                    line for line in stream if line[:11] in wanted
                ]
                data[src, t] = {
                    r["date"]: Decimal(r[field]) for r in csv.DictReader(selected)
                }
        for a, b, values in s.monthly(self.periods):
            for (src, t), prices in data.items():
                if t not in values or values[t][src]["value"] is None:
                    continue
                self.assertTrue(all(d in prices for d in self.periods[a, b]))
                self.assertAlmostEqual(
                    values[t][src]["value"], float(prices[b] / prices[a] - 1), places=13
                )
                checks += 1
        self.assertEqual(checks, 204)

    def read(self, lines):
        return s.read_prices(lines, set(self.days), "fnspid")

    def test_prefix(self):
        short = [self.rows[0]] + [
            x for x in self.rows[1:] if x.split(",", 1)[0] in self.days
        ]
        self.assertEqual(self.read(short), self.read(self.rows))
        self.assertEqual(self.read(short), self.read(short + ["1992-02-03,broken"]))
        self.assertEqual(
            s.estimate(self.days, self.read(short), "NOT_21_SESSIONS"),
            self.jan["AAPL"]["fnspid"],
        )

    def test_holes(self):
        for d in (self.days[0], self.days[8], self.days[-1]):
            drop = [r for r in self.rows if not r.startswith(d + ",")]
            self.assertEqual(
                s.estimate(self.days, self.read(drop), "OK"), s.missing("MISSING_" + d)
            )

    def test_excluded_quote(self):
        lines = ["date,close,adj close\n", '1991-11-28,"\n', "1991-11-29,100,100\n"]
        self.assertEqual(
            s.read_prices(lines, {"1991-11-29"}, "fnspid"),
            {"1991-11-29": (100.0, 100.0)},
        )
        self.assertEqual(
            s.read_prices(lines, {"1991-11-28", "1991-11-29"}, "fnspid"),
            {"1991-11-28": "INVALID", "1991-11-29": (100.0, 100.0)},
        )

    def test_duplicate(self):
        edge = next(r for r in self.rows if r.startswith(JAN[0] + ","))
        self.assertEqual(
            s.estimate(self.days, self.read(self.rows + [edge]), "OK"),
            s.missing("DUPLICATE_" + JAN[0]),
        )

    def test_invalid(self):
        for name in ("close", "adj close"):
            for bad in ("0", "-1", "nan", "inf", ""):
                row = ["1"] * 7
                row[0] = JAN[0]
                row[self.rows[0].split(",").index(name)] = bad
                parsed = self.read([self.rows[0], ",".join(row)])
                self.assertEqual(parsed[JAN[0]], "INVALID")

    def test_membership_and_event(self):
        prices = self.read(self.rows)
        for flag in ("CROSSING", "START_NO_CLOSE", "END_NO_CLOSE", "END_OUTSIDE"):
            self.assertEqual(s.estimate(self.days, prices, flag), s.missing(flag))
        with patch.object(
            s.tape, "event_rows", return_value=[{"day": JAN[1], "ticker": "AAPL"}]
        ):
            vals = next(s.monthly({JAN: self.days}))[2]
        self.assertEqual(vals["AAPL"]["fnspid"], s.missing("CROSSING"))
        self.assertEqual(vals["JPM"], self.jan["JPM"])

    def test_window(self):
        r = s.query("1997-01-31", "AAPL")
        self.assertEqual(len(r["history"]), 37)
        self.assertEqual(r["history"][0]["start"], JAN[0])
        self.assertEqual(s.query("2021-11-30", "AAPL")["history"], [])
        with self.assertRaises(ValueError):
            s.query("1992-01-31", "AAPL")

    def test_outside(self):
        self.assertEqual(
            s.query(s.pairs.FIRST, "MSFT")["history"][1]["fnspid"], s.missing("OUTSIDE")
        )

    def test_short_answer(self):
        result = s.query(s.pairs.FIRST, "JPM")
        self.assertIn("расходятся", s.at_end(result, "1992-03-31"))
        self.assertNotIn("расходятся", s.at_end(result, JAN[1]))
        with self.assertRaises(ValueError):
            s.at_end(result, "1992-01-30")

    def test_counts(self):
        rows, summary = report.report()
        self.assertEqual(
            summary["first_members_calendar_gaps"],
            {"months": 22, "members_missing_every_time": 409, "IBM_in_group": True},
        )
        self.assertEqual([r["new"] for r in rows[:3]], [0, 4, 4])
        self.assertEqual(
            [summary["totals"][k] for k in ("members", "s03", "new", "unknown")],
            [19000, 7522, 95, 11383],
        )
        self.assertEqual(
            [(r["ticker"], r["end"], r["new"]) for r in summary["conflicts"]],
            [
                ("JPM", "1992-03-31", True),
                ("JPM", "1994-03-31", True),
                ("JPM", "1994-12-30", False),
            ],
        )

    @unittest.skipUnless(
        os.environ.get("R125_PAIRS"), "Только локальная сверка с производной R125"
    )
    def test_original_fields_and_coverage(self):
        root = Path(os.environ["R125_PAIRS"])
        for t, expected in (
            ("AAPL", (37, 60)),
            ("JPM", (37, 60)),
            ("KO", (35, 58)),
            ("WBA", (26, 49)),
            ("MSFT", (26, 29)),
        ):
            old = s.outcomes.query(s.pairs.FIRST, t, root)
            new = s.query(s.pairs.FIRST, t, root)
            coverage = tuple(
                sum(
                    any(line[name]["value"] is not None for name in names)
                    for line in new["history"]
                )
                for names in (("snapshot", "s03"), ("snapshot", "s03", *s.NAMES))
            )
            self.assertEqual(coverage, expected)
            for line in new["history"]:
                for key in (*s.NAMES, "daily_comparison"):
                    line.pop(key)
            self.assertEqual(old, new)


if __name__ == "__main__":
    unittest.main()
