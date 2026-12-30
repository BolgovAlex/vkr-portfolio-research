"""Авторские проверки отбора, границы времени и сверки архива."""

from collections import Counter
import csv
from datetime import date, datetime, timedelta, timezone
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import inspect
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
T = 100
CUTOFF = datetime(2021, 3, 31, 23, tzinfo=timezone.utc)
BEFORE = CUTOFF - timedelta(microseconds=1)


def load_run():
    spec = spec_from_file_location("r111_run", ROLE / "run.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load_run()
selection, frame, pick, diagnostics = (run.load(name) for name in ("selection", "inputs", "pick", "diagnostics"))


def record(rank, price7=1, price2=1):
    return dict(rank=rank, price7=price7, price2=price2, bars2=1, cfo=0)


def fixture(keys=("Z", "A", "B")):
    months = selection.history(T)
    flags = {s: {key: record(rank) for rank, key in enumerate(keys)} for s in (*months, T)}
    ready = {(s, key): BEFORE for s in months for key in keys}
    return flags, ready


class Scoped(dict):
    def __init__(self, values, permitted):
        super().__init__(values)
        self.permitted = permitted

    def _check(self, key):
        month = key[0] if isinstance(key, tuple) else key
        if month not in self.permitted:
            raise AssertionError(f"Вне разрешенного окна {key}")

    def __contains__(self, key):
        self._check(key)
        return super().__contains__(key)

    def __getitem__(self, key):
        self._check(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._check(key)
        return super().get(key, default)


class SelectionTests(unittest.TestCase):
    def test_api_and_exact_historical_dates(self):
        self.assertEqual(tuple(inspect.signature(selection.choose).parameters), ("t", "flags", "ready", "cutoff", "mask"))
        self.assertEqual(tuple(selection.history(T)), tuple(range(39, 99)))

    def test_cutoff_is_strict_for_equal_instant_in_different_zone(self):
        flags, ready = fixture()
        eastern = timezone(timedelta(hours=-4))
        ready[98, "Z"] = CUTOFF.astimezone(eastern)
        ready[39, "B"] = (CUTOFF + timedelta(seconds=1)).astimezone(eastern)
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price7"), ["A"])
        ready[98, "Z"] = BEFORE.astimezone(eastern)
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price7"), ["Z", "A"])

    def test_whole_month_missing_is_unknown_and_no_moving_window(self):
        flags, ready = fixture()
        flags[38] = flags[T - 2]
        flags[T - 1] = flags.pop(T - 2)
        ready[T - 1, "Z"] = BEFORE
        self.assertIsNone(selection.choose(T, flags, ready, CUTOFF, "price7"))
        self.assertIsNone(selection.choose(T, flags, ready, CUTOFF, "price2"))

    def test_missing_individual_row_and_missing_timing(self):
        flags, ready = fixture()
        del flags[56]["A"]
        del ready[98, "B"]
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price7"), ["Z"])
        flags[T]["Z"]["price7"] = 0
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price7"), [])
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price2"), ["Z"])

    def test_mask_must_hold_at_each_historical_month(self):
        flags, ready = fixture()
        flags[42]["Z"]["price7"] = 0
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price7"), ["A", "B"])
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price2"), ["Z", "A", "B"])

    def test_key_order_depends_on_current_rank_only(self):
        flags, ready = fixture()
        flags[42]["Z"], flags[42]["A"] = record(1), record(0)
        reversed_flags = {s: dict(reversed(list(row.items()))) for s, row in reversed(list(flags.items()))}
        self.assertEqual(selection.choose(T, reversed_flags, ready, CUTOFF, "price7"), ["Z", "A", "B"])
        flags[T]["Z"], flags[T]["A"] = record(1), record(0)
        self.assertEqual(selection.choose(T, flags, ready, CUTOFF, "price7"), ["A", "Z", "B"])

    def test_future_and_skipped_month_are_never_accessed(self):
        flags, ready = fixture()
        prior = set(selection.history(T))
        baseline = selection.choose(T, flags, ready, CUTOFF, "price7")
        flags.update({T - 1: object(), T + 1: object(), T + 2: object()})
        ready.update({(T - 1, "A"): object(), (T, "A"): object(), (T + 1, "A"): object()})
        self.assertEqual(selection.choose(T, Scoped(flags, prior | {T}), Scoped(ready, prior),
                                          CUTOFF, "price7"), baseline)

    def test_exact_input_types(self):
        flags, ready = fixture()
        for t, cutoff, mask in ((True, CUTOFF, "price7"), (T, CUTOFF.replace(tzinfo=None), "price7"),
                                (T, CUTOFF, "bars2")):
            with self.subTest(t=t, cutoff=cutoff, mask=mask), self.assertRaisesRegex(ValueError, "^STOP "):
                selection.choose(t, flags, ready, cutoff, mask)
        flags[T]["A"] = record(0)
        with self.assertRaisesRegex(ValueError, "STOP rank/"):
            selection.choose(T, flags, ready, CUTOFF, "price7")
        flags[T]["A"] = record(1)
        flags[40]["A"]["price7"] = False
        with self.assertRaisesRegex(ValueError, "STOP feature/price7"):
            selection.choose(T, flags, ready, CUTOFF, "price7")

    def test_last_is_in_ascending_rank_order_and_overlap(self):
        ordered = [f"X{i:02}" for i in range(23)]
        groups = selection.groups(ordered)
        self.assertEqual(groups["FIRST"], ordered[:16])
        self.assertEqual(groups["LAST"], ordered[7:])
        self.assertEqual(len(set(groups["FIRST"]) & set(groups["LAST"])), 9)
        self.assertEqual(selection.groups(ordered[:15]), {})


class DiagnosticsTests(unittest.TestCase):
    def test_departure_reasons_and_shifts_are_distinct(self):
        left = ["A", "B", "P", "U", "Z", "D"]
        right = ["B", "N", "A", "X", "Y", "S"]
        flags, ready = fixture((*left, "N", "X", "Y", "S", "END"))
        flags[T - 1] = dict(flags[T])
        del flags[T]["U"]
        flags[T]["Z"]["price7"] = 0
        ready[T - 2, "D"] = CUTOFF
        before = {"FIRST": left, "LAST": ["END"]}
        after = {"FIRST": right, "LAST": ["END"]}
        pool = [*right, "P", "END"]
        changes, exits, moves = diagnostics.compare_groups(T, before, after, pool, {T: {"cutoff": CUTOFF}},
                                                          flags, ready, selection)
        self.assertEqual(changes[0], dict(t=T, group="FIRST", kept=2, entered=4, removed=4, shifted=2))
        reasons = {row["key"]: row["reason"] for row in exits}
        self.assertEqual(reasons, {"P": "SLICE_BOUNDARY", "U": "CURRENT_KEY_ABSENT",
                                   "Z": "CURRENT_PRICE7_MISSING", "D": "HISTORY_TIMING_LATE"})
        delayed = next(row for row in exits if row["key"] == "D")
        self.assertEqual((delayed["first_failed_s"], delayed["failed_months"]), (T - 2, 1))
        mover = next(row for row in moves if row["key"] == "B")
        self.assertEqual((mover["delta"], mover["kept_before_delta"], mover["right_at_old_slot"]), (-1, -1, "N"))

    def test_timing_validates_next_month_and_no_early_availability(self):
        dates = {400: {"signal": date(2021, 1, 29)}, 401: {"signal": date(2021, 2, 26)}}
        fields = frame.TIMING_FIELDS
        pair = dict(s=400, key="Z", end="2021-02-26", available="2021-02-26T22:00:00+00:00")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "timing.csv.gz"
            for change in ({}, {"end": "2021-02-25"}, {"available": "2021-02-25T22:00:00Z"}):
                with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader()
                    writer.writerow(pair | change)
                if change:
                    with self.assertRaisesRegex(ValueError, "STOP timing/400/Z/end"):
                        frame.timing(path, dates)
                else:
                    self.assertEqual(frame.timing(path, dates), {(400, "Z"): datetime(2021, 2, 26, 22,
                                                                                      tzinfo=timezone.utc)})


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary, cls.views = run.calculate(REPO)

    def test_scope_and_ordered_reference(self):
        self.assertEqual(self.summary["checks"], dict(calendar=300, members=5600, prefix=300))
        self.assertEqual(self.summary["statuses"], dict(NO_PANEL=37, WARMUP=61, THIN=27, READY=175))
        self.assertEqual(self.summary["ready"]["full_management_years"], list(range(2008, 2022)))
        self.assertEqual(self.summary["price2_check"]["equal_feature_flags"], 63968)
        self.assertEqual(self.summary["price2_check"]["same_keys"], 202)
        self.assertEqual(self.summary["market_admission"], "STOP")
        self.assertEqual(self.summary["market_result"], "UNKNOWN")
        self.assertEqual(self.summary["market_years_completed"], 0)

    def test_counts_changes_departures_and_right_boundary(self):
        self.assertEqual(tuple(self.tables["pools"][0]), frame.POOL_FIELDS)
        changes = self.tables["changes"]
        self.assertEqual(tuple(changes[0]), ("t", "group", "kept", "entered", "removed", "shifted"))
        self.assertEqual(Counter(row["group"] for row in changes), {"FIRST": 174, "LAST": 174})
        self.assertEqual({row["t"] for row in changes}, set(range(426, 600)))
        self.assertTrue(all(row["kept"] + row["removed"] == row["kept"] + row["entered"] == 16 for row in changes))
        d = self.summary["transitions"]
        self.assertEqual(d["unique_departures"]["reasons"], {"SLICE_BOUNDARY": 106, "CURRENT_KEY_ABSENT": 58})
        self.assertEqual((d["FIRST"]["shifted"], d["LAST"]["shifted"]), (333, 412))
        self.assertEqual((d["FIRST"]["different_key_at_slot"], d["LAST"]["different_key_at_slot"]), (407, 508))
        self.assertEqual((d["FIRST"]["longest_same_set"]["months"], d["LAST"]["longest_same_set"]["months"]), (13, 8))
        right_censored = [row for row in self.tables["tenure"] if row["endpoint"] == "RIGHT_CENSORED"]
        self.assertEqual(Counter(row["group"] for row in right_censored), {"FIRST": 16, "LAST": 16})
        self.assertEqual({row["end_t"] for row in right_censored}, {599})

    def test_pick_absence_warmup_and_known_zero(self):
        for t, status, width in ((336, "NO_PANEL", None), (397, "WARMUP", None), (398, "THIN", 0)):
            with self.subTest(t=t):
                view = pick.pick_at(REPO, t, "FIRST", frame, selection)
                self.assertEqual((view["status"], view["price7"], view["keys"]), (status, width, None))

    def test_cli_text_and_json_from_physical_prefix(self):
        path = run.TASK / "frame"
        t = 425
        cut = frame.calendar(REPO / path / "calendar.csv", through=t)[t]["cutoff"]
        history = set(selection.history(t))
        command = [sys.executable, "-I", "-B", str(ROLE / "pick.py"), "--t", str(t), "--group", "FIRST"]
        filters = {
            "calendar.csv": lambda row: int(row["t"]) <= t,
            "features.csv.gz": lambda row: int(row["t"]) in history | {t},
            "timing.csv.gz": lambda row: int(row["s"]) in history and datetime.fromisoformat(row["available"]) < cut,
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / path).mkdir(parents=True)
            for name, keep in filters.items():
                opener = gzip.open if name.endswith(".gz") else open
                with (opener(REPO / path / name, "rt", encoding="utf-8", newline="") as source,
                      opener(root / path / name, "wt", encoding="utf-8", newline="") as dest):
                    reader = csv.DictReader(source)
                    writer = csv.DictWriter(dest, fieldnames=reader.fieldnames)
                    writer.writeheader()
                    rows = list(reader)
                    eligible = [row for row in rows if keep(row)]
                    self.assertLess(len(eligible), len(rows))
                    writer.writerows(eligible)
            for option in ([], ["--json"]):
                full = subprocess.check_output(command + option, cwd=REPO, text=True)
                short = subprocess.check_output(command + option, cwd=root, text=True)
                self.assertEqual(full, short)
                if option:
                    self.assertEqual(json.loads(full), self.views["pick_425_first"])
                else:
                    self.assertIn("READY, окно 364..423", full)


if __name__ == "__main__":
    unittest.main()
