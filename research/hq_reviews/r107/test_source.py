"""Вымышленные ключи для проверки фильтра, пропусков и диагностик по концу периода"""

import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

spec = spec_from_file_location("aggregate", Path(__file__).with_name("aggregate.py"))
a = module_from_spec(spec)
spec.loader.exec_module(a)
s = a.src


class Synthetic(unittest.TestCase):
    def test_calendar(self):
        dates = a.sequence()
        self.assertEqual((dates[0], dates[61], dates[-1]), (196611, 197112, 202111))
        self.assertEqual(len(set(dates)), 661)
        self.assertEqual(
            s.permitted(
                np.array([196610, 196611, 202111, 202112], dtype="int32")
            ).tolist(),
            [False, True, True, False],
        )
        with self.assertRaisesRegex(ValueError, "month format"):
            s.permitted(np.array([196613], dtype="int32"))

    def test_missing(self):
        x = [np.array([2, 4])] * 124
        x[61] = None
        r = a.counts(x)
        self.assertIsNone(r[0]["n1"])
        self.assertEqual(r[1]["n1"], 2)
        self.assertIsNone(r[-2]["n62"])
        self.assertEqual(r[-1]["n62"], 2)
        self.assertIsNone(r[-1]["back"])
        histories, flows, terminal, _ = a.compare_tail(x)
        self.assertIsNone(histories[0]["n1"])
        self.assertIsNone(flows[0]["lost1"])
        self.assertIsNone(terminal[-2]["last62"])

    def test_duplicate(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            s.monthly(np.array([197112, 197112]), np.array([1, 1]))

    def test_exit_and_return(self):
        x = [np.array([1, 2])] * 62 + [np.array([2, 3]), np.array([1, 3])]
        r = a.counts(x)
        self.assertEqual([m["n62"] for m in r], [2, 1, 0])
        self.assertEqual([m["back"] for m in r], [0, 0, 1])
        _, flows, ending, _ = a.compare_tail(x)
        self.assertEqual(flows[0]["lost62"], 1)
        self.assertEqual(ending[0]["last1"], 1)
        self.assertEqual(ending[-1]["last1"], 2)

    def test_tables(self):
        x = {k: np.array([1, 2, 3]) for k in a.sequence()}
        del x[197201]
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "out"
            a.build(x, folder)
            self.assertEqual(
                len((folder / "changes.csv").read_text().splitlines()), 600
            )
            self.assertEqual(
                len((folder / "current.csv").read_text().splitlines()), 601
            )
            self.assertIn("50,,,3,3,3", (folder / "windows.csv").read_text())
