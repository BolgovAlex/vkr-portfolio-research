from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase

import numpy as np

spec = spec_from_file_location("cross115", Path(__file__).with_name("intersection.py"))
mod = module_from_spec(spec)
spec.loader.exec_module(mod)


class Prepare(TestCase):
    def setUp(self):
        self.rows = {
            "key": np.arange(1, 7),
            "full": np.array([True] * 5 + [False]),
            "p_run": np.array([59, 60, 67, 0, 61, 65]),
            "end_price": np.array([0, 1, 2, 3, 4, 0]),
        }
        self.refs = {
            "all": {
                "n": 5,
                "absent": 1,
                "positive": 1,
                "quote": 1,
                "zero": 1,
                "blank": 1,
            },
            "p60": {
                "n": 3,
                "absent": 0,
                "positive": 1,
                "quote": 1,
                "zero": 0,
                "blank": 1,
            },
        }

    def test_histories(self):
        answer = mod.classify(self.rows, self.refs, set(range(1, 8)))
        self.assertEqual(
            answer["all"], dict.fromkeys((*mod.CODES, "missing_key", "not_selected"), 1)
        )
        self.assertEqual(
            answer["p60"],
            {
                "missing_key": 1,
                "not_selected": 3,
                "positive": 1,
                "quote": 1,
                "blank": 1,
            },
        )

    def test_corrupt(self):
        for field, value in (("key", 1), ("end_price", 5), ("p_run", -1)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                mod.classify(
                    dict(self.rows, **{field: np.full(6, value)}), self.refs, {1}
                )

    def test_outcome_totals(self):
        for group in mod.GROUPS:
            for field in ("n", *mod.CODES):
                with (
                    self.subTest(group=group, field=field),
                    self.assertRaises(ValueError),
                ):
                    mod.classify(
                        self.rows,
                        dict(
                            self.refs, **{group: dict(self.refs[group], **{field: 9})}
                        ),
                        {2},
                    )

    def test_digest(self):
        with self.assertRaises(ValueError):
            mod.checked_bytes(b"not an archive", "0" * 64)

    def test_joint_key(self):
        gap = {
            "archive_ticker": "A",
            "mark_source": "PERMNO 16",
            "gap_start": "2002-03-15",
            "effective_date": "2002-03-14",
        }
        self.assertEqual(mod.targets([gap], []), ({"2002-03": {16}}, 0))
        self.assertEqual(
            mod.targets([dict(gap, gap_start="2002-04-01")], []),
            ({"2002-03": {16}, "2002-04": {16}}, 0),
        )
        for src in ("PERMNO 16 PERMNO 2", "PERMNO A", "other"):
            self.assertIsNone(mod.identify(dict(gap, mark_source=src), []))

    def test_fund(self):
        row = {"archive_ticker": "CBE-201211", "effective_date": "2000-01-03"}
        first = {
            "archive_ticker": row["archive_ticker"],
            "as_of_date": row["effective_date"],
            "permno": "16",
        }
        self.assertEqual(mod.identify(row, [first, first]), 16)
        self.assertIsNone(mod.identify(row, [first, dict(first, permno="21")]))
        self.assertIsNone(mod.identify(row, [dict(first, as_of_date="2000-01-02")]))

    def test_special_not_exchange(self):
        example = {
            "archive_ticker": "CMX-200703",
            "effective_date": "2007-03-22",
            "gap_start": "2007-03-22",
            "note": "merger_confirmed. специальный дивиденд 21 марта",
            "cash_usd": "7.50",
            "successor": "B",
            "ratio": "1",
        }
        (item,) = mod.public.terms([example], [])
        self.assertEqual(
            (item["cash"], item["special"], item["record"]), ("", "7.50", "2007-03-21")
        )
        with self.assertRaises(ValueError):
            mod.public.terms([example, example], [])

    def test_cutoff(self):
        self.assertFalse(mod.years_ok(["1996-12"]))
        self.assertTrue(mod.years_ok(["2002-11", "2021-12"]))
        self.assertFalse(mod.years_ok(["2022-01"]))
