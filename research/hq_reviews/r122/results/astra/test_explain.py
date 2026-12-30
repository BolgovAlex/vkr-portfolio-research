"""Проверки на короткой книге и на предоставленных строках разработки"""

import importlib.util
import unittest
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
SPEC = importlib.util.spec_from_file_location("run_astra", Path(__file__).with_name("run.py"))
if not SPEC or not SPEC.loader:
    raise ImportError("run")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
explain = run.api.explain


class Contract(unittest.TestCase):
    def setUp(self):
        c = self.calendar = [dict(year="2021", model="B", date=date) for date in (
            "2020-12-31", "2021-01-04", "2021-01-05", "2021-01-06")]
        self.marks: list[dict] = [dict(x, values=v) for x, v in zip(
            c, ({}, {"a": F(22)}, {"b": F(28)}, {"b": F(29)}), strict=True)]
        self.states: list[dict] = [dict(x, nav=F(value), other=F(i == 2, 2)) for i, (x, value)
                       in enumerate(zip(c, ("100", "101.9", "100.1", "101.1"), strict=True))]
        self.fills = [
            dict(c[1], issue="a", qty="2", price="10", fee="0.1"),
            dict(c[2], issue="a", qty="-2", price="12", fee="0.2"),
            dict(c[2], issue="b", qty="4", price="8", fee="0.1")]
        self.args: tuple[list[dict], ...] = (c, self.marks, self.states, self.fills)

    def test_pure_exact_exit_and_entry(self):
        before = deepcopy(self.args)
        first, buy, exit_day, move = explain(*self.args)
        self.assertEqual(self.args, before)
        self.assertEqual(first, dict(self.calendar[0], gain=F(0), repricing={}, costs=F(0),
                                     other=F(0), residual=F(0), weights={}))
        self.assertEqual(buy["repricing"], {"a": F(2)})
        self.assertEqual(buy["weights"], {"a": F(220, 1019)})
        self.assertEqual(exit_day, dict(self.calendar[2], gain=F("-1.8"), repricing={"a": F(2), "b": F(-4)},
                                        costs=F("0.3"), other=F("0.5"), residual=F(0),
                                        weights={"b": F(280, 1001)}))
        self.assertEqual(move["repricing"], {"b": F(1)})
        for event in (first, buy, exit_day, move):
            for name in ("gain", "costs", "other", "residual"):
                self.assertIsInstance(event[name], F)
            self.assertEqual(event["residual"], 0)

    def test_unknown_mark_local_to_adjacent_changes(self):
        self.marks[1]["values"]["a"] = None
        _, buy, exit_day, move = explain(*self.args)
        self.assertIsNone(buy["weights"]["a"])
        self.assertEqual(exit_day["repricing"], {"a": None, "b": F(-4)})
        self.assertEqual(exit_day["weights"]["b"], F(280, 1001))
        self.assertIsNone(exit_day["residual"])
        self.assertEqual(exit_day["gain"], F("-1.8"))
        self.assertEqual(move["residual"], 0)

    def test_unknown_denominator_and_recovery(self):
        self.states[1]["nav"] = None
        _, buy, exit_day, move = explain(*self.args)
        self.assertEqual(buy["weights"], {"a": None})
        self.assertIsNone(buy["gain"])
        self.assertIsNone(exit_day["gain"])
        self.assertEqual(exit_day["repricing"]["a"], 2)
        self.assertEqual(exit_day["costs"], F("0.3"))
        self.assertEqual(move["gain"], F(1))
        self.states[1]["nav"] = F(0)
        self.assertIsNone(explain(*self.args)[1]["weights"]["a"])

    def test_missing_flow_and_unpriced_trade(self):
        self.fills[1]["price"] = "UNKNOWN"
        self.states[2]["other"] = None
        day = explain(*self.args)[2]
        self.assertEqual(day["repricing"], {"a": None, "b": F(-4)})
        self.assertIsNone(day["residual"])
        self.assertEqual(day["costs"], F("0.3"))
        self.fills[1].update(price="12", fee="UNKNOWN")
        day = explain(*self.args)[2]
        self.assertIsNone(day["costs"])
        self.assertEqual(day["repricing"]["a"], F(2))

    def test_mismatch_and_union_including_deals(self):
        self.states[2]["other"] -= F(1, 10**6)
        self.assertEqual(explain(*self.args)[2]["residual"], F(1, 10**6))
        self.fills.append(dict(self.calendar[2], issue="c", qty="1", price="7", fee="0"))
        day = explain(*self.args)[2]
        self.assertEqual(day["repricing"]["c"], -7)
        self.assertNotIn("c", day["weights"])
        self.assertEqual(day["residual"], F("7.000001"))

    def test_bad_keys_and_values(self):
        for i, source in enumerate(("calendar", "valuations", "states", "fills")):
            for action in ("duplicate", "book", "date"):
                args = deepcopy(self.args)
                if action == "duplicate":
                    args[i].append(args[i][0])
                elif action == "book":
                    args[i][1]["model"] = "H"
                else:
                    args[i][1]["date"] = "2021-01-07" if i == 0 else "2021-01-01"
                with self.subTest(source=source, action=action), self.assertRaisesRegex(ValueError, source):
                    explain(*args)
        for key, raw in (("qty", "2.0"), ("qty", "0"), ("price", "0"), ("price", "nan"),
                         ("fee", "-1"), ("issue", ""), ("date", "2020-12-31")):
            fills = deepcopy(self.fills)
            fills[0][key] = raw
            with self.subTest(key=key, raw=raw), self.assertRaisesRegex(ValueError, "fills"):
                explain(*self.args[:3], fills)
        with self.assertRaisesRegex(ValueError, "states"):
            explain(self.calendar, self.marks, self.states[:-1], self.fills)
        self.marks[1]["values"]["a"] = F(-1)
        with self.assertRaisesRegex(ValueError, "valuations"):
            explain(*self.args)
        self.marks[1]["values"]["a"] = F(2)
        self.states[3]["nav"] = "101.1"
        with self.assertRaisesRegex(ValueError, "states"):
            explain(*self.args)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = run.inputs(ROOT)
        cls.tables, cls.peaks = run.calculate(cls.sources)

    def test_all_closings_against_source(self):
        controls = run.index(self.sources["controls"], "controls", "year", "model", "date")
        accounts = run.index(self.sources["accounts"], "accounts", "year", "model", "date")
        fills = run.index(self.sources["fills"], "fills", "year", "model", "date", "issue")
        positions = defaultdict(list)
        for p in self.tables["positions"]:
            key = p["year"], p["model"], p["date"]
            issue = p["issue"]
            positions[key].append(p)
            self.assertEqual(p["closing_qty"], p["prior_qty"] + p["qty"])
            if p["qty"]:
                trade = fills.pop((*key, issue))
                self.assertEqual(p["signed_nominal"], int(trade["qty"]) * F(trade["price"]))
                self.assertEqual(p["costs"], F(trade["fee"]))
                self.assertEqual(p["costs"], abs(p["signed_nominal"]) * F(3, 10000))
            else:
                self.assertEqual(p["signed_nominal"], 0)
                self.assertEqual(p["costs"], 0)
            if p["closing_qty"]:
                self.assertEqual(p["weight"], p["value"] / F(controls[key]["nav_usd"]))
                carry = p["prior_qty"] * (p["mark"] - p["prior_mark"]) if p["prior_qty"] else 0
                traded = p["qty"] * (p["mark"] - p["price"]) if p["qty"] else 0
                self.assertEqual(p["repricing"], carry + traded)
            else:
                self.assertEqual(p["weight"], "")
                self.assertEqual(p["repricing"], p["prior_qty"] * (p["price"] - p["prior_mark"]))
        self.assertFalse(fills)
        self.assertEqual(len(self.tables["daily"]), 2280)
        for row in self.tables["daily"]:
            key = row["year"], row["model"], row["date"]
            record = controls.pop(key)
            parts = positions[key]
            self.assertEqual(sum(p["value"] for p in parts), F(record["marked_positions_usd"]))
            self.assertEqual(sum(p["closing_qty"] > 0 for p in parts), int(record["position_count"]))
            self.assertEqual(row["nav"], F(record["nav_usd"]))
            self.assertEqual(row["cum_gain"], row["nav"] - 100000)
            self.assertEqual(row["from_start"], row["cum_repricing"] - row["cum_costs"] + row["cum_other"])
            self.assertEqual(row["status"], "MATCH")
            self.assertEqual(row["gain"], sum(p["after_costs"] for p in parts) + row["other"])
            self.assertEqual(row["turnover"], sum(abs(p["signed_nominal"]) for p in parts))
            self.assertEqual(row["stocks_change"] + row["money_change"], row["gain"])
            money = sum(F(x) for k, x in accounts[key].items() if k.endswith("_usd"))
            self.assertEqual(money + row["stocks"], row["nav"])
        self.assertFalse(controls)
        self.assertEqual(len(self.tables["books"]), 9)

    def test_prefix_no_later_records(self):
        # Начальный сигнал, первое исполнение, промежуточный день и сигнал перед продажей
        for year, end in (("2019", "2018-12-31"), ("2021", "2021-01-04"),
                          ("2020", "2020-06-22"), ("2019", "2019-11-29")):
            subset = {name: [r for r in rows if r["date"] <= end and
                             (name == "marks" or (r["year"], r["model"]) == (year, "B"))]
                      for name, rows in self.sources.items()}
            _, data, marks = next(run.groups(subset))
            prefix = list(run.book_rows(data, marks))
            for file, result in (("daily", [d for d, _ in prefix]),
                                 ("positions", [p for _, parts in prefix for p in parts])):
                self.assertEqual(result, [r for r in self.tables[file] if r["year"] == year
                                          and r["model"] == "B" and r["date"] <= end])

    def test_missing_close_no_trade_price_substitution(self):
        _, data, marks = next(run.groups(self.sources))
        del marks["2019-01-02", "81"]
        rows = list(run.book_rows(data, marks))
        d, parts = rows[1]
        issue = next(r for r in parts if r["issue"] == "81")
        self.assertEqual(issue["price"], 28)
        self.assertIsNone(issue["value"])
        self.assertIsNone(issue["weight"])
        self.assertEqual(d["gain"], F("-23.537538"))
        self.assertEqual([x["status"] for x, _ in rows[:4]], ["MATCH", "UNKNOWN", "UNKNOWN", "MATCH"])
        self.assertIsNone(rows[-1][0]["cum_repricing"])
        self.assertEqual(rows[-1][0]["cum_gain"], F("19347.619602"))

    def test_mismatch_kept_and_not_assigned_to_other(self):
        _, data, marks = next(run.groups(self.sources))
        modified = deepcopy(data)
        modified["controls"][1]["nav_usd"] = "99976.462463"
        rows = list(run.book_rows(modified, marks))
        d, parts = rows[1]
        self.assertEqual(d["status"], "MISMATCH")
        self.assertEqual(d["other"], 0)
        self.assertEqual(sum(r["repricing"] for r in parts), 0)
        self.assertEqual(d["nav_gap"], F(1, 10**6))
        self.assertEqual(d["residual"], F(1, 10**6))
        self.assertEqual(rows[2][0]["residual"], -F(1, 10**6))
        self.assertEqual(rows[3][0]["status"], "MATCH")

    def test_sales_and_purchases(self):
        for r in self.tables["daily"]:
            if r["date"] in ("2019-01-02", "2021-01-04"):
                self.assertEqual(r["buys"], r["stocks_change"])
                self.assertEqual(r["gain"], -r["costs"])
                self.assertEqual(r["other"], 0)
        p = next(p for p in self.tables["positions"] if (p["date"], p["model"], p["issue"])
                 == ("2019-12-02", "B", "400"))
        self.assertEqual((p["prior_qty"], p["closing_qty"]), (164, 0))
        self.assertEqual(p["after_costs"], F("-50.57104"))

    def test_maximum_from_control_differences(self):
        nav = {(r["year"], r["model"], r["date"]): F(r["nav_usd"]) for r in self.sources["controls"]}
        self.assertEqual(len(self.tables["spreads"]), 2271)
        self.assertEqual([p["date"] for p in self.peaks], ["2019-05-13", "2020-06-22", "2021-01-06"])
        for peak in self.peaks:
            year = peak["year"]
            changes = {}
            dates = sorted(d for y, m, d in nav if y == year and m == "B")
            for before, day in zip(dates, dates[1:]):
                changes[day] = ((nav[year, "B", day] - nav[year, "H", day])
                                - (nav[year, "B", before] - nav[year, "H", before]))
            self.assertEqual(peak["gain"], changes[peak["date"]])
            self.assertEqual(abs(peak["gain"]), max(map(abs, changes.values())))
            detail = [r for r in self.tables["peak_issues"] if r["year"] == year]
            self.assertEqual(sum(p["B_H"] for p in detail), peak["repricing"])
            for pair in ("B-H", "M-H", "B-M"):
                r = next(r for r in self.tables["spreads"] if r["date"] == peak["date"] and r["pair"] == pair)
                self.assertEqual(r["gain"], sum(p[pair.replace("-", "_")] for p in detail) - r["costs"] + r["other"])


if __name__ == "__main__":
    unittest.main()
