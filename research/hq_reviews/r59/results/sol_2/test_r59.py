from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from adapter import MODELS, canonical, walk
from journal import HEADERS, Journal, compare_paths, read_json, table_rows
from run import run, static_schedule
from synthetic import A, B, END, NEW, PAYMENT, RELEASE, SALE, SECOND, START, T2, THIRD, Fixture, slots


class WalkTests(unittest.TestCase):
    def replay(self, case="baseline", path="nominal"):
        fixture, records = Fixture(path, case), []
        result = walk(path, slots(path), fixture, records.append)
        return result, records, fixture.calls

    def test_synthetic_paths_start_fresh_and_close_all_nine_days(self):
        left, records, calls = self.replay()
        right, other, right_calls = self.replay(path="zero")
        for result in (left, right):
            self.assertEqual((result["status"], result["scope"], result["last_common"]), ("OK", "SYNTHETIC_ONLY", END))
        self.assertEqual(left["accounts"], right["accounts"])
        self.assertEqual(calls, right_calls)
        self.assertEqual(sum(r["kind"] == "decision" for r in records), 9)
        self.assertEqual(sum(r["kind"] == "session" for r in records), 27)
        for row in [*records[:3], *other[:3]]:
            account = row["request"]["account"]
            self.assertEqual((account["date"], account["cash_micro"], account["stock"]), (START, 100_000_000_000, {}))
        self.assertNotEqual(records[0]["slot"], other[0]["slot"])
        self.assertEqual(records[0]["packet_sha256"], other[0]["packet_sha256"])
        self.assertEqual(records[0]["packet_sha256"], sha256(canonical(records[0]["packet"]).encode()).hexdigest())

    def test_all_packages_are_saved_before_any_prices_and_accounts_are_owned(self):
        fixture = Fixture("nominal")
        traces, own = [], {}

        def call(req):
            model, account = req["model"], req["account"]
            if model in own:
                self.assertEqual(account, own[model])
            if req["op"] == "session":
                saved = [r["model"] for r in traces if r["kind"] == "decision" and r["date"] == req["signal"]]
                self.assertEqual(saved, list(MODELS))
            ans = fixture(req)
            if req["op"] == "session":
                own[model] = deepcopy(ans["advance"]["account"])
            return ans

        inputs = slots("nominal")
        snapshot = deepcopy(inputs)
        result = walk("nominal", inputs, call, traces.append)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(inputs, snapshot)
        self.assertEqual(result["accounts"], own)
        first = next(r for r in traces if r["kind"] == "session" and r["model"] == "H")
        self.assertEqual(first["response"]["advance"]["account"]["stock"], {A: 800})
        self.assertEqual([r["request"]["orders"] for r in traces if r["kind"] == "session"
                          and r["date"] == T2], [[], [], []])

    def test_sale_refusal_payment_and_t2(self):
        result, rows, calls = self.replay()
        self.assertEqual(result["status"], "OK")
        sessions = {(r["model"], r["date"]): r["response"] for r in rows if r["kind"] == "session"}
        h = {day: sessions["H", day]["advance"]["account"] for day in (SALE, PAYMENT, T2, RELEASE)}
        self.assertNotIn(A, h[SALE]["stock"])
        self.assertEqual(h[SALE]["stock"], {NEW: 197})
        self.assertEqual(h[SALE]["rights"][0]["amount_micro"], 200_000_000)
        self.assertEqual(h[SALE]["unsettled"][0]["amount_micro"], 75_977_200_000)
        self.assertEqual(h[SALE]["unsettled"][0]["release"], RELEASE)
        self.assertEqual(h[PAYMENT]["rights"], [])
        self.assertEqual(h[PAYMENT]["cash_micro"] - h[SALE]["cash_micro"], 200_000_000)
        self.assertEqual(h[T2]["cash_micro"], h[PAYMENT]["cash_micro"])
        self.assertEqual(h[RELEASE]["cash_micro"] - h[T2]["cash_micro"], 75_977_200_000)
        self.assertEqual(h[RELEASE]["unsettled"], [])
        self.assertEqual(sessions["B", SALE]["market"]["fills"][0]["filled"], 0)
        self.assertEqual(sessions["B", SALE]["advance"]["account"]["stock"], {B: 50})
        empty = next(r for r in rows if r["kind"] == "decision" and r["date"] == SECOND and r["model"] == "M")
        self.assertEqual(empty["packet"]["orders"], [])
        self.assertEqual(empty["packet"]["reserve_micro"], 0)
        self.assertEqual(len(empty["packet_sha256"]), 64)
        self.assertIn(("decision", "M", THIRD), calls)

    def test_stop_before_second_window_is_executed(self):
        result, log, calls = self.replay("second_package_stop")
        self.assertEqual((result["status"], result["last_common"]), ("STOP", SECOND))
        self.assertEqual(result["partial_accounts"], {})
        self.assertEqual(calls[-2:], [("decision", "H", SECOND), ("decision", "B", SECOND)])
        self.assertEqual((log[-2]["kind"], log[-2]["model"]), ("decision", "H"))
        self.assertEqual(log[-1]["issues"], log[-1]["response"]["issues"])

    def test_mid_day_failure_retains_closed_prefix_and_known_partial(self):
        result, log, calls = self.replay("mid_day_unknown")
        self.assertEqual((result["status"], result["last_common"]), ("UNKNOWN", SECOND))
        self.assertEqual(calls[-2:], [("session", "H", SALE), ("session", "B", SALE)])
        self.assertEqual({a["date"] for a in result["accounts"].values()}, {SECOND})
        self.assertEqual(set(result["partial_accounts"]), {"H"})
        self.assertEqual(result["partial_accounts"]["H"]["date"], SALE)
        self.assertEqual(result["partial_accounts"]["H"], log[-2]["response"]["advance"]["account"])
        self.assertEqual(log[-1]["response"]["issues"], result["issues"])

    def test_one_price_per_security_per_day(self):
        result, log, calls = self.replay("inconsistent_price")
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["last_common"], SECOND)
        self.assertEqual(result["issues"][0]["key"], f"nominal/M/{SALE}/prices_cents/{A}")
        self.assertEqual(set(result["partial_accounts"]), {"H", "B"})
        self.assertEqual(calls[-1], ("session", "M", SALE))

    def test_mandatory_refusal_keeps_position_and_blocks_next_package(self):
        result, log, calls = self.replay("mandatory_exit")
        self.assertEqual((result["status"], result["last_common"]), ("STOP", THIRD))
        self.assertEqual(result["accounts"]["B"]["stock"], {B: 50})
        self.assertEqual((log[-1]["kind"], log[-1]["model"], log[-1]["date"]), ("stop", "B", THIRD))
        self.assertFalse(any(op == "decision" and d == THIRD for op, _, d in calls))
        self.assertEqual(log[-1]["issues"][0]["key"], f"{SALE}/{B}")

    def test_early_credit_rejected_at_signal_and_close(self):
        premature, records, calls = self.replay("early_sale_reserve")
        self.assertEqual(premature["issues"][0]["key"], f"nominal/H/{SECOND}/decision/reserve_micro")
        self.assertEqual(calls[-1], ("decision", "H", SECOND))
        self.assertEqual(records[-1]["response"]["orders"][-1]["change"], 921)
        self.assertGreater(records[-1]["response"]["reserve_micro"], records[-1]["request"]["account"]["cash_micro"])
        premature, records, calls = self.replay("early_sale_credit")
        self.assertEqual(premature["issues"][0]["key"], f"nominal/H/{SALE}/cash_micro")
        self.assertEqual(calls[-1], ("session", "H", SALE))
        self.assertEqual(premature["last_common"], SECOND)
        self.assertEqual(premature["partial_accounts"], {})

    def test_release_must_be_a_calendar_open(self):
        result, rows, calls = self.replay("out_of_session_release")
        self.assertEqual((result["status"], result["last_common"]), ("STOP", SECOND))
        self.assertEqual(result["issues"][0]["key"], f"nominal/H/{SALE}/fills/{A}/release")
        self.assertEqual(rows[-1]["response"]["market"]["fills"][0]["release"], "2031-02-08")
        self.assertEqual(calls[-1], ("session", "H", SALE))

    def test_wrong_path_or_gapped_signal_stop_before_callback(self):
        for field, value in (("path", "zero"), ("signal", "2031-02-04"), ("model", "M")):
            with self.subTest(field=field):
                source, called, journal = slots("nominal"), [], []
                source[3][field] = value
                result = walk("nominal", source, called.append, journal.append)
                self.assertEqual(result["status"], "STOP")
                self.assertEqual(called, [])
                self.assertEqual(journal[0]["kind"], "stop")

    def test_save_failure_never_allows_price_requests(self):
        fixture, journal = Fixture("nominal"), []

        def save(row):
            if row["kind"] == "decision":
                raise OSError("Искусственная ошибка записи")
            journal.append(row)

        result = walk("nominal", slots("nominal"), fixture, save)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(fixture.calls, [("decision", "H", START)])
        self.assertEqual(journal[0]["issues"][0]["key"], f"nominal/H/{START}/save")

    def test_mutated_request_stops_and_keeps_original(self):
        fixture, journal = Fixture("zero"), []

        def call(req):
            ans = fixture(req)
            req["account"]["cash_micro"] = 0
            return ans

        result = walk("zero", slots("zero"), call, journal.append)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(journal[0]["request"]["account"]["cash_micro"], 100_000_000_000)
        self.assertEqual(result["accounts"]["H"]["cash_micro"], 100_000_000_000)


class JournalTests(unittest.TestCase):
    def prepare(self, folder, path, case="baseline"):
        journal = Journal(folder, path)
        result = walk(path, slots(path), Fixture(path, case), journal)
        journal.finish(result)
        return result

    def test_canonical_projection_and_independent_comparison(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            nominal, zero = home / "nominal", home / "zero"
            self.prepare(zero, "zero")
            self.assertFalse(nominal.exists())
            self.prepare(nominal, "nominal")
            comparison = compare_paths(nominal, zero)
            self.assertTrue(comparison["equal"])
            self.assertEqual(comparison["files_compared"], 12)
            self.assertIsNone(comparison["first_difference"])
            self.assertTrue(all(result["equal"] for result in comparison["checks"].values()))
            for model in MODELS:
                for name, fields in HEADERS.items():
                    projected = table_rows(nominal / model / (name + ".csv"), fields)
                    with (ROOT / f"research/hq_reviews/r25/pilot/nominal/{model}/{name}.csv").open("rb") as source:
                        self.assertEqual(source.readline().decode().strip().split(","), list(fields))
                    if name == "daily":
                        self.assertEqual(len(projected), 10)
                        self.assertEqual(projected[0]["archive_nav_usd"], "100000")
            fill = table_rows(nominal / "B/fills.csv", HEADERS["fills"])[-1]
            self.assertEqual((fill["execution"], fill["archived_fill"], fill["commission_usd"]), (SALE, "0", "0"))

    def test_report_first_daily_and_sidecar_boundaries(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            left = home / "nominal"
            self.prepare(left, "nominal")
            cases = (
                ("different_price", "daily", END),
                ("different_right", "rights", SECOND),
                ("different_release", "settlement", SALE),
                ("different_target", "packets", SECOND),
            )
            for case, category, first_day in cases:
                with self.subTest(case=case):
                    right = home / case
                    self.prepare(right, "zero", case)
                    result = compare_paths(left, right)
                    self.assertEqual(result["status"], "OK", result)
                    self.assertFalse(result["equal"])
                    self.assertEqual(result["first_difference"]["date"], first_day)
                    if category in result["checks"]:
                        self.assertEqual(result["checks"][category]["first_difference"]["date"], first_day)
                    else:
                        self.assertEqual(result["first_difference"]["table"], category)

    def test_incomplete_walk_is_kept_out_of_canonical_daily_comparison(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            left, right = home / "nominal", home / "zero"
            self.prepare(left, "nominal")
            self.prepare(right, "zero", "mid_day_unknown")
            comparison = compare_paths(left, right)
            self.assertEqual((comparison["status"], comparison["files_compared"]), ("UNKNOWN", 0))
            status = read_json(right / "status.json")
            self.assertEqual(status["partial_accounts"]["H"]["date"], SALE)
            for model in MODELS:
                self.assertEqual(table_rows(right / model / "daily.csv", HEADERS["daily"])[-1]["date"], SECOND)
            self.assertTrue(any(f'"date":"{SALE}"' in r and '"kind":"session"' in r
                                for r in (right / "journal.jsonl").read_text().splitlines()))

    def test_missing_signal_mark_never_filled_from_future_close(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            left, right = home / "nominal", home / "zero"
            self.assertEqual(self.prepare(left, "nominal", "missing_signal_mark")["status"], "OK")
            self.prepare(right, "zero")
            status = read_json(left / "status.json")
            self.assertEqual(status["canonical_status"], "UNKNOWN")
            self.assertEqual(status["canonical_issues"][0]["key"], f"nominal/H/{START}/marks_cents/{A}")
            self.assertEqual(table_rows(left / "H/signals.csv", HEADERS["signals"])[0]["mark_usd"], "")
            self.assertEqual(compare_paths(left, right)["status"], "UNKNOWN")


class StaticTests(unittest.TestCase):
    def test_closed_calendar(self):
        rows, first = static_schedule(ROOT)
        self.assertEqual(len(rows), 72)
        self.assertEqual(len(first), 6)
        for path in ("nominal", "zero"):
            for model in MODELS:
                own = [r for r in rows if (r["path"], r["model"]) == (path, model)]
                self.assertEqual(len(own), 12)
                self.assertEqual(sum(r["sessions"] for r in own), 252)
                self.assertEqual({r["authorization"] for r in own}, {"NOT_GRANTED"})
                self.assertIn(f"{path}/{model}/2019-12-31/decision", first)

    def test_replay_and_unknown_input(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            out = home / "repeat"
            self.assertEqual(run(ROOT, out), 0)
            actual = {f.relative_to(out): f.read_bytes() for f in out.rglob("*") if f.is_file()}
            saved = HERE / "output"
            expected = {f.relative_to(saved): f.read_bytes() for f in saved.rglob("*") if f.is_file()}
            self.assertEqual(actual.keys(), expected.keys())
            self.assertTrue(all(actual[k] == expected[k] for k in actual))
            self.assertEqual(run(home, home / "missing"), 2)
            status = read_json(home / "missing/status.json")
            self.assertEqual(status["status"], "UNKNOWN")
            self.assertEqual(status["annual_slots"]["used"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
