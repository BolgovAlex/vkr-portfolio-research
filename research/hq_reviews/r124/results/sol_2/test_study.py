import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from api import FIELDS, series, tape
from study import EXAMPLE_DAY, FIRST_SIGNAL, LAST_SIGNAL, PATCH_FIELDS, calculate, targeted_aapl


class PublishedInputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.days = tape.dates(LAST_SIGNAL)
        with patch.object(tape, "months", wraps=tape.months) as read:
            cls.data = calculate(cls.days, tape.SHARED)
            if read.call_count != 1 or read.call_args is None:
                raise AssertionError("Ожидается один последовательный проход")
            cls.requested = read.call_args.args[0]

    def test_all_windows_have_exact_bounds_and_reuse_blocks(self):
        rows = self.data["windows"]
        first = self.days.index(FIRST_SIGNAL)
        self.assertEqual(len(rows), 300)
        self.assertEqual(rows[-1]["asof"], LAST_SIGNAL)
        self.assertEqual(len(self.data["feature_days"]), 359)
        self.assertEqual(self.data["month_blocks"], 361)
        self.assertEqual(len(self.requested), len(set(self.requested)))
        self.assertEqual((self.requested[0], self.requested[-1]), (EXAMPLE_DAY, LAST_SIGNAL))
        for index, row in enumerate(rows, start=first):
            self.assertEqual((row["asof"], row["first_day"], row["last_day"], row["months"]),
                             (self.days[index], self.days[index - 61], self.days[index - 2], 60))
            for ticker in ("aapl", "aapl_with_early", "mbi"):
                self.assertEqual(sum(row[f"{ticker}_{state}"] for state in ("full", "partial", "empty", "outside")), 60)

    def test_aapl_releases_three_fields_only_in_first_signal(self):
        rows = self.data["windows"]
        aapl = self.data["first_history"]["AAPL"][0]
        self.assertEqual(aapl["day"], EXAMPLE_DAY)
        self.assertEqual(aapl["state"], "PARTIAL")
        self.assertEqual(tuple(field for field in FIELDS if aapl["values"][field] is None), PATCH_FIELDS)
        self.assertEqual(tuple(self.data["aapl_patch"].values()),
                         (0.17511563154382492, 0.371359497736997, 0.03580317593921951))
        self.assertEqual((rows[0]["aapl_full"], rows[0]["aapl_with_early_full"]), (10, 11))
        self.assertEqual([row["asof"] for row in rows if row["aapl_changed_rows"]], [FIRST_SIGNAL])
        self.assertEqual(rows[1]["first_day"], "1991-12-31")
        self.assertEqual(rows[1]["aapl_full"], rows[1]["aapl_with_early_full"])

    def test_targeted_patch_refuses_conflicting_sources_and_preserves_base(self):
        _, base, extra = next(tape.months([EXAMPLE_DAY]))
        source = next(row for row in extra if row["ticker"] == "AAPL" and row["source"] == "early")
        original = next(row for row in base if row["ticker"] == "AAPL")
        patched, _ = targeted_aapl({"AAPL": original}, [source])
        for field in FIELDS:
            if field in PATCH_FIELDS:
                self.assertIsNone(original["values"][field])
            else:
                self.assertEqual(patched["AAPL"]["values"][field], original["values"][field])
        conflicting = source | {"source": "verified", "id": "test-conflict"}
        for candidates in ([source, source], [source, conflicting]):
            with self.assertRaisesRegex(ValueError, "несовпадение свидетельств"):
                targeted_aapl({"AAPL": original}, candidates)

    def test_mbi_signal_membership_and_missing_means_different_states(self):
        rows = self.data["windows"]
        before, signal = self.data["mbi_entry"]
        self.assertEqual((before["day"], before["state"]), ("1996-11-29", "OUTSIDE"))
        self.assertEqual((signal["day"], signal["state"]), (FIRST_SIGNAL, "FULL"))
        self.assertEqual([row["state"] for row in self.data["first_history"]["MBI"]], ["OUTSIDE"] * 60)
        self.assertEqual(rows[1]["mbi_outside"], 60)
        self.assertEqual((rows[2]["asof"], rows[2]["last_day"], rows[2]["mbi_full"]),
                         ("1997-02-28", FIRST_SIGNAL, 1))
        totals = {
            state: sum(row["months"] for row in self.data["periods"] if row["ticker"] == "MBI" and row["state"] == state)
            for state in ("FULL", "PARTIAL", "EMPTY", "OUTSIDE")
        }
        self.assertEqual(totals, {"FULL": 108, "PARTIAL": 42, "EMPTY": 6, "OUTSIDE": 203})

    def test_real_hum_gap_is_explicit_and_return_restores_only_observed_row(self):
        example = self.data["hum_reentry"]
        self.assertEqual((example["last_seen"], example["first_outside"], example["last_outside"],
                          example["returned"], example["outside_months"]),
                         ("1993-02-26", "1993-03-31", "1995-11-30", "1995-12-29", 33))
        by_day = {row["day"]: row for row in self.data["first_history"]["HUM"]}
        gap = [row for day, row in by_day.items() if example["first_outside"] <= day <= example["last_outside"]]
        self.assertEqual(len(gap), 33)
        self.assertTrue(all(row["state"] == "OUTSIDE" and row["values"] is None for row in gap))
        returned = by_day[example["returned"]]
        self.assertEqual(returned["state"], "PARTIAL")
        self.assertEqual(sum(value is not None for value in returned["values"].values()), 10)
        self.assertEqual(example["missing_fields_at_return"], ["momentum_252"])

    def test_first_two_signals_run_with_future_payload_physically_absent(self):
        through = "1997-01-31"
        dates = [day for day in self.days if day <= through]
        cursor = next(row for row in tape.read(tape.SHARED / "market.csv") if row["day"] == through)
        limit = int(cursor["start"]) + int(cursor["size"])
        with TemporaryDirectory() as root:
            shared = Path(root)
            shutil.copyfile(tape.SHARED / "market.csv", shared / "market.csv")
            with (tape.SHARED / "market.gz").open("rb") as stream:
                (shared / "market.gz").write_bytes(stream.read(limit))
            partial = calculate(dates, shared)
        self.assertEqual(partial["windows"], self.data["windows"][:2])
        self.assertEqual(partial["first_history"], self.data["first_history"])

    def test_first_history_uses_exact_eligible_payload_only(self):
        row = self.data["windows"][0]
        dates = [day for day in self.days if row["first_day"] <= day <= row["last_day"]]
        base_by_day = {day: {r["ticker"]: r for r in base} for day, base, _ in tape.months(dates)}
        for ticker, expected in self.data["first_history"].items():
            self.assertEqual(series(dates, base_by_day, ticker), expected)
