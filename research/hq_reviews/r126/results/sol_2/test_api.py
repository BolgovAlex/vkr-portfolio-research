import importlib.util
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from api import window


def synthetic_calendar():
    cursor = date(1989, 1, 1)
    end = date(1997, 1, 31)
    sessions = []
    while cursor <= end:
        if cursor.weekday() < 5:
            sessions.append(cursor.isoformat())
        cursor += timedelta(days=1)
    days = list({day[:7]: day for day in sessions}.values())
    return days, sessions


class WindowTests(unittest.TestCase):
    def setUp(self):
        days, sessions = synthetic_calendar()
        self.days = days[:-1]
        self.asof = self.days[-1]
        self.sessions = [day for day in sessions if day <= self.asof]

    def test_exact_shape_and_253_includes_start(self):
        result = window(self.asof, self.days, self.sessions)
        pairs = result["pairs"]
        self.assertEqual(set(result), {"asof", "pairs", "signal_first_session"})
        self.assertEqual(len(pairs), 60)
        self.assertEqual(pairs[0]["start"], self.days[-62])
        self.assertEqual(pairs[-1]["start"], self.days[-3])
        self.assertEqual(pairs[-1]["end"], self.days[-2])
        for pair in pairs:
            self.assertEqual(set(pair), {"start", "end", "first_session", "sessions"})
            start = self.sessions.index(pair["start"])
            self.assertEqual(pair["first_session"], self.sessions[start - 252])
            self.assertEqual(pair["sessions"], self.sessions.index(pair["end"]) - start)
        self.assertEqual(result["signal_first_session"], self.sessions[-253])

    def test_requires_exact_prefix_and_end(self):
        for days, sessions in (
            (self.days[:-1], self.sessions),
            (self.days, self.sessions[:-1]),
            (self.days + ["1997-01-31"], self.sessions),
            (self.days, self.sessions + ["1997-01-02"]),
        ):
            with self.assertRaisesRegex(ValueError, "точной датой"):
                window(self.asof, days, sessions)

    def test_rejects_missing_month_and_wrong_last_session(self):
        missing = self.days[:-2] + [self.asof]
        with self.assertRaisesRegex(ValueError, "неполон"):
            window(self.asof, missing, self.sessions)
        wrong = self.days[:-2] + ["1996-11-28", self.asof]
        with self.assertRaisesRegex(ValueError, "последней сессией"):
            window(self.asof, wrong, self.sessions)

    def test_rejects_missing_start_prehistory(self):
        days = self.days[-62:]
        sessions = [day for day in self.sessions if day >= days[0]]
        with self.assertRaisesRegex(ValueError, "Нет 253"):
            window(self.asof, days, sessions)

    def test_rejects_duplicate_and_noncanonical_sessions(self):
        for sessions in ([self.sessions[0], *self.sessions], [
            self.sessions[0].replace("-", ""), *self.sessions[1:],
        ]):
            with self.assertRaisesRegex(ValueError, "формата"):
                window(self.asof, self.days, sessions)

    def test_api_import_and_computation_do_not_open_inputs(self):
        spec = importlib.util.spec_from_file_location("assembly_role", Path(__file__).with_name("api.py"))
        assert spec is not None and spec.loader is not None
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        with patch.object(Path, "open", side_effect=AssertionError("Доступ к диску из API")):
            self.assertEqual(len(api.window(self.asof, self.days, self.sessions)["pairs"]), 60)
