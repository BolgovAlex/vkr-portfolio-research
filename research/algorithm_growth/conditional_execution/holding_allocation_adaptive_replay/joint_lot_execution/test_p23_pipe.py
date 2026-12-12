"""Проверка передачи принятого P23 через штатный multiprocessing.Pipe."""

import json
import unittest
from dataclasses import dataclass
from datetime import date
from decimal import localcontext
from hashlib import sha256
from multiprocessing.reduction import ForkingPickler
from pickle import PicklingError
from struct import pack
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from pandas.testing import assert_frame_equal
from threadpoolctl import threadpool_limits

from ..exact_transfer import run as p23
from .run import Archive, archive_feed

FIRST = date(2021, 4, 30)
LAST = date(2021, 6, 1)
P23_SHA256 = "707b57ed1d5b1751f0d0e6e4e15dad84888707840b4883626dd33f5ebc13595e"


def prepare_p23_archive():
    _, parent, accepted, pairs, *_ = p23.prepare()
    if min(pairs) != FIRST or max(pairs.values()) != LAST:
        raise ValueError("Разрешены только даты принятого P23")
    tape, settings, windows, *config = p23.p19.inputs(parent, accepted, pairs)
    return Archive(
        tape,
        settings,
        {day: windows[day] for day in pairs},
        *config,
        parent["policy_settings"],
    ).through(LAST)


def flatten_events(tape):
    return {
        (day, security_id): row
        for day, rows in tape[1].items()
        for security_id, row in rows.items()
    }


@dataclass
class BrokenArchive:
    tape: tuple

    def through(self, _):
        return self


def prepare_broken_archive():
    unsupported = next(pd.DataFrame({"value": [1]}).itertuples(index=False))
    return BrokenArchive((None, {}, unsupported))


class P23PipeTests(unittest.TestCase):
    def assert_view_equal(self, original, received, last):
        self.assertEqual(max(received.tape[3]), last)
        self.assertLessEqual(
            received.tape[0].index.get_level_values("date").max().date(), last
        )
        self.assertTrue(all(day <= last for day in received.tape[1]))
        self.assertTrue(all(day <= last for day in received.tape[2]))
        self.assertTrue(all(day <= last for day in received.windows))
        self.assertTrue(all(day <= last for day, _ in received.rights.valuation_only))

        assert_frame_equal(original.tape[0], received.tape[0], check_exact=True)
        self.assertEqual(set(original.tape[2]), set(received.tape[2]))
        for day in original.tape[2]:
            assert_frame_equal(
                original.tape[2][day], received.tape[2][day], check_exact=True
            )
        self.assertEqual(original.tape[3:], received.tape[3:])
        self.assertEqual(original.rights, received.rights)

        self.assertEqual(set(original.windows), set(received.windows))
        for day, (before_names, before_values) in original.windows.items():
            after_names, after_values = received.windows[day]
            self.assertEqual(before_names, after_names)
            self.assertEqual(before_values.dtype, after_values.dtype)
            self.assertEqual(before_values.shape, after_values.shape)
            self.assertEqual(before_values.tobytes(), after_values.tobytes())

        before, after = flatten_events(original.tape), flatten_events(received.tape)
        self.assertEqual(set(before), set(after))
        for key, row in before.items():
            self.assertIsInstance(after[key], SimpleNamespace)
            fields = row._asdict()
            self.assertEqual(tuple(fields), tuple(vars(after[key])))
            for name, value in fields.items():
                actual = getattr(after[key], name)
                self.assertIs(type(value), type(actual))
                if isinstance(value, float):
                    self.assertEqual(pack("!d", value), pack("!d", actual))
                elif pd.isna(value):
                    self.assertTrue(pd.isna(actual))
                else:
                    self.assertEqual(value, actual)
        return after

    def test_round10_events_and_p23_books_after_spawn_pipe(self):
        with localcontext() as money, threadpool_limits(limits=1):
            money.prec = 40
            archive = prepare_p23_archive()
        original = archive.through(LAST)
        before = flatten_events(original.tape)
        in_session = [
            row for (day, _), row in before.items() if day in original.tape[3]
        ]
        self.assertTrue(in_session)
        self.assertEqual(
            {type(row).__module__ + "." + type(row).__name__ for row in in_session},
            {"pandas.core.frame.Pandas"},
        )
        with self.assertRaises(PicklingError):
            ForkingPickler.dumps(in_session[0])
        cash_events = sum(
            not pd.isna(row.cash_usd) and row.cash_usd != 0 for row in in_session
        )
        self.assertGreater(cash_events, 0)
        self.assertTrue(original.tape[7])

        with archive_feed(prepare_p23_archive, boundaries=(FIRST, LAST)) as read:
            first = read(FIRST)
            received = read(LAST)
        self.assert_view_equal(archive.through(FIRST), first, FIRST)
        events = self.assert_view_equal(original, received, LAST)

        wire_inputs = (
            received.tape,
            received.settings,
            received.windows,
            received.rights,
            received.config,
            received.rule,
            received.profile,
            received.grid,
            received.design_seeds,
            received.risk_seeds,
        )
        with patch.object(p23.p19, "inputs", return_value=wire_inputs):
            result = p23.run()
        claims = {
            name: len(rows) for name, rows in result["ending_dividend_claims"].items()
        }
        self.assertTrue(all(claims.values()))
        body = (
            json.dumps(
                p23.p19.settlement.plain(result),
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
            + "\n"
        ).encode()
        self.assertEqual(sha256(body).hexdigest(), P23_SHA256)
        self.assertEqual(body, (p23.HERE / "result.json").read_bytes())

        print(
            "P23 spawn/Pipe",
            json.dumps(
                {
                    "sessions": len(received.tape[3]),
                    "event_rows_in_p23": len(in_session),
                    "nonzero_cash_events_in_p23": cash_events,
                    "event_rows_total": len(events),
                    "execution_status_keys": len(received.tape[7]),
                    "halt_keys": len(received.tape[6]),
                    "windows": len(received.windows),
                    "valuation_only_right_keys": len(received.rights.valuation_only),
                    "open_dividend_claims_by_book": claims,
                    "result_sha256": sha256(body).hexdigest(),
                },
                sort_keys=True,
            ),
            flush=True,
        )

    def test_pipe_send_failure_reports_boundary(self):
        with (
            archive_feed(prepare_broken_archive, boundaries=(FIRST,)) as read,
            self.assertRaisesRegex(
                RuntimeError, r"Ошибка передачи ленты на 2021-04-30: PicklingError:"
            ),
        ):
            read(FIRST)


if __name__ == "__main__":
    unittest.main()
