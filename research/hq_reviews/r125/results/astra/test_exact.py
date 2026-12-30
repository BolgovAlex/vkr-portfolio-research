"""Автономные проверки на вымышленных строках, без входных файлов"""

import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
from pathlib import Path


spec = spec_from_file_location("unit_astra", Path(__file__).with_name("run.py"))
if not spec or not spec.loader:
    raise ImportError("run")
run = module_from_spec(spec)
spec.loader.exec_module(run)
exact = run.api.exact
S, E = "2001-11-30", "2001-12-31"


def fixture(**updates):
    return dict(dict(start=S, end=E, ticker="ZZ-X", start_seen=True, end_status="SEEN",
                     crossing=False, sessions=21, endpoint=0.25, left="MISSING",
                     right="EXCLUDED", factor=None), **updates)


class Eligibility(unittest.TestCase):
    def test_exact_value_and_immutability(self):
        for x in (0, 0.0, -0.75, 0.1, 1.0, 2.4):
            row = fixture(endpoint=x)
            before = deepcopy(row)
            result = exact(row)
            self.assertEqual(row, before)
            self.assertEqual(result, {"value": x, "reason": "OK"})
            self.assertIs(result["value"], row["endpoint"])

    def test_statuses(self):
        for edits, reason in [
            (dict(start_seen=False), "START_NO_CLOSE"),
            (dict(end_status="OUTSIDE"), "END_OUTSIDE"),
            (dict(end_status="NO_CLOSE"), "END_NO_CLOSE"),
            (dict(crossing=True), "CROSSING"),
            (dict(endpoint=None), "NO_ENDPOINT"),
            (dict(sessions=20), "NOT_21_SESSIONS"),
            (dict(sessions=22), "NOT_21_SESSIONS")]:
            with self.subTest(reason=reason):
                self.assertEqual(exact(fixture(**edits)), {"value": None, "reason": reason})

    def test_eligibility_product(self):
        for n, seen, end, event, x in product((15, 19, 20, 21, 22, 23), (False, True),
                ("SEEN", "OUTSIDE", "NO_CLOSE"), (False, True), (None, 0, -0.2, 0.3)):
            valid = seen and end == "SEEN" and not event and n == 21 and x is not None
            answer = exact(fixture(sessions=n, start_seen=seen, end_status=end, crossing=event, endpoint=x))
            self.assertEqual(answer["reason"] == "OK", valid)
            self.assertEqual(answer["value"], x if valid else None)

    def test_no_dependency_on_other_series(self):
        row = fixture()
        minimal = {k: v for k, v in row.items() if k not in ("factor", "left", "right")}
        observed = fixture(left="wiki", right="wiki", factor=1.0)
        self.assertEqual(exact(minimal), exact(row))
        self.assertEqual(exact(observed), exact(row))
        observed["endpoint"] = None
        self.assertIsNone(exact(observed)["value"])
        self.assertEqual(exact(fixture(start=E, end="2002-01-31"))["reason"], "OK")

    def test_bad_shape(self):
        for field in ("ticker", "start", "end", "sessions", "start_seen", "end_status", "crossing", "endpoint"):
            row = fixture()
            del row[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                exact(row)
        for arg in (None, [], "ZZ"):
            with self.assertRaises(ValueError):
                exact(arg)
        for edits in (dict(start="2001-11-31"), dict(end="20011231"), dict(end=S),
                      dict(end="2002-01-31"), dict(start=E, end=S), dict(ticker=" "),
                      dict(start_seen=1), dict(end_status="UNKNOWN"), dict(crossing=0)):
            with self.assertRaises(ValueError):
                exact(fixture(**edits))
        for bad in (True, "21", 0, -1, 21.0, 33):
            with self.assertRaisesRegex(ValueError, "sessions"):
                exact(fixture(sessions=bad))
        for bad in (True, "0", -1, -2.0, float("nan"), float("inf")):
            with self.assertRaisesRegex(ValueError, "endpoint"):
                exact(fixture(endpoint=bad))


class Panel(unittest.TestCase):
    def test_joint_is_not_an_endpoint_filter(self):
        inputs = {"ZZ-A": (True, None), "ZZ-B": (True, 0), "ZZ-C": (True, -0.25), "ZZ-D": (False, None)}
        rows = [fixture(ticker="ZZ-A", endpoint=0.0), fixture(ticker="ZZ-B", endpoint=0.5),
                fixture(ticker="ZZ-C", end_status="OUTSIDE", endpoint=None),
                fixture(ticker="ZZ-D", start_seen=False, endpoint=None)]
        counts, mask, _, _ = run.month(S, E, inputs, rows)
        self.assertEqual(mask, {"ZZ-A": "Y", "ZZ-B": "B", "ZZ-C": "F", "ZZ-D": "N"})
        self.assertEqual((counts["feature"], counts["exact"], counts["joint"]), (2, 2, 1))
        self.assertEqual(counts["only_s03"], 2)
        self.assertEqual(counts["snapshot"], 0)
        self.assertEqual(run.combine([counts])["empty_with_s03"], 1)
        self.assertEqual(run.presence([mask, {"ZZ-A": "B"}])[1]["s03_status"], "BX")

    def test_counterfactual_changes_only_session_filter(self):
        inputs = {"ZZ-A": (True, 0.2), "ZZ-B": (True, 0.0), "ZZ-C": (True, 0.1)}
        rows = [fixture(ticker="ZZ-A", sessions=22),
                fixture(ticker="ZZ-B", sessions=22, crossing=True),
                fixture(ticker="ZZ-C", sessions=22, endpoint=None)]
        counts, _, _, _ = run.month(S, E, inputs, rows)
        self.assertEqual((counts["raw_endpoint"], counts["ignore_length"], counts["calendar_error"]), (2, 1, 1))
        self.assertEqual(counts["exact"], 0)

    def test_differences_on_intersection_only(self):
        inputs = {"ZZ-A": (True, 0.125), "ZZ-B": (True, 0.0), "ZZ-C": (True, 0.0)}
        rows = [fixture(ticker="ZZ-A", left="wiki", right="wiki", factor=1.125),
                fixture(ticker="ZZ-B", left="wiki", right="wiki", factor=1.25, endpoint=None),
                fixture(ticker="ZZ-C")]
        counts, _, _, comp = run.month(S, E, inputs, rows)
        self.assertEqual((counts["intersection"], counts["only_snapshot"], counts["only_s03"]), (1, 1, 1))
        self.assertEqual(comp, (0.125, 0.125, 1))

    def test_row_key_conflicts(self):
        inputs = {"ZZ-X": (True, 0.5)}
        for rows in ([fixture(), fixture()], [fixture(ticker="ZZ-Y")], [fixture(start=E)],
                     [fixture(start_seen=False)], []):
            with self.assertRaises(ValueError):
                run.month(S, E, inputs, rows)
        with self.assertRaisesRegex(ValueError, "метки"):
            run.month(S, E, dict(inputs, other=(True, None)), [fixture()])

    def test_maturity_and_cut(self):
        dates = [f"{1992 + i // 12}-{i % 12 + 1:02d}-28" for i in range(63)]
        rows = []
        for s, e in zip(dates, dates[1:]):
            c, _, _, _ = run.month(s, e, {"ZZ-X": (True, 0)}, [fixture(start=s, end=e)])
            rows.append(c)
        first = run.window(dates[61], rows[:60], dates[:60], dates[60])
        self.assertEqual(first["joint"], 60)
        rows[60]["joint"] = 0
        self.assertEqual(first, run.window(dates[61], rows[:60], dates[:60], dates[60]))
        later = run.window(dates[62], rows[1:61], dates[1:61], dates[61])
        self.assertEqual(later["joint"], 59)
        with self.assertRaises(ValueError):
            run.window(dates[61], rows[1:61], dates[1:61], dates[61])
        with self.assertRaises(ValueError):
            run.window(dates[61], rows[:59], dates[:59], dates[59])
        with self.assertRaises(ValueError):
            run.window(dates[61], rows[:60], dates[:60], dates[59])


if __name__ == "__main__":
    unittest.main()
