"""Проверки общего решения на отдельных заявках, без продолжения траектории"""

import copy
import itertools
import json
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

S = spec_from_file_location("joint", Path(__file__).with_name("joint.py"))
joint = module_from_spec(S)
S.loader.exec_module(joint)
d = joint.d


def toy():
    return {
        "opening": 89000000,
        "nav": 100000000,
        "rows": {
            "A": {"old": 2, "mark": 500, "sent": -1, "limit": 495},
            "B": {"old": 1, "mark": 100, "sent": -1, "limit": 100},
            "C": {"old": 0, "mark": 250, "sent": 5, "limit": 251},
        },
    }


class Package(unittest.TestCase):
    def test_partial(self):
        p = toy()
        for mode in ("I", "II"):
            answers = []
            best = None
            for n in range(6):
                q = d.truncate(p, n)
                values = []
                for x, y, z in itertools.product((0, -1), (0, -1), range(n + 1)):
                    if mode == "II" and (not x or not y):
                        continue
                    fills = {k: t for k, t in zip("ABC", (x, y, z), strict=True) if t}
                    val = d.position(q, fills, d.prices(q, fills))
                    values.append(val)
                worst = d.certified(q, mode)
                for key in ("s80", "s10"):
                    self.assertEqual(min(v[key] for v in values), worst[key])
                if all(d.ok(v) for v in values):
                    best = n
                answers.append(worst)
            self.assertEqual(d.decide(p, mode)["action"]["keep"], best)
            self.assertEqual(best, None if mode == "I" else 3)
            self.assertEqual(len(answers), 6)

    def test_sales_can_hurt_other_names(self):
        p = toy()
        self.assertEqual(d.position(p, {}, {})["s10"], 0)
        self.assertEqual(d.position(p, {"B": -1}, {"B": 100})["s10"], -300)
        self.assertEqual(d.decide(p, "I")["action"]["status"], "STOP")

    def test_cannot_spend_sale(self):
        p = toy()
        ans = d.position(p, {"A": -1}, {"A": 496})
        self.assertEqual((ans["cash"], ans["sales"]), (p["opening"], 496 * 9997))
        p.update(opening=0, nav=11000000)
        with self.assertRaisesRegex(ValueError, "STOP"):
            d.decide(p, "II")

    def test_two_boundaries(self):
        with patch.object(joint, "outcomes", side_effect=AssertionError):
            a = d.decide(d.example("H", 0), "I")
            self.assertEqual(
                (a["action"]["keep"], a["limit"]["s10"], a["failure"]["s10"]),
                (7468, 4504, -8787),
            )

    def test_no_outcome_on_input(self):
        with patch.object(d, "read", side_effect=AssertionError):
            p = toy()
            q = copy.deepcopy(p)
            a = d.decide(p, "II")
            self.assertEqual(q, p)
            q["rows"] = dict(reversed(q["rows"].items()))
            self.assertEqual(a, d.decide(q, "II"))

    def test_full_only_after_sales(self):
        p = d.example("H", 1)
        self.assertEqual(d.decide(p, "I")["action"]["status"], "STOP")
        self.assertEqual(d.decide(p, "II")["action"]["status"], "FULL")
        fills = {k: v["sent"] for k, v in p["rows"].items() if v["sent"]}
        fills["T002"] += 1
        self.assertLess(d.position(p, fills, d.prices(p, fills))["s10"], 0)

    def test_duplicate(self):
        with self.assertRaisesRegex(ValueError, "STOP"):
            json.loads('{"nav":1,"nav":2}', object_pairs_hook=d.unique)

    def test_missing(self):
        p = toy()
        p["rows"]["A"]["limit"] = None
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            d.decide(p, "I")
        p["rows"]["A"]["limit"] = True
        with self.assertRaisesRegex(ValueError, "STOP"):
            d.decide(p, "II")

    def test_commitment(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(joint, "outcomes", side_effect=AssertionError),
            patch.object(joint, "FROZEN", "0" * 64),
            self.assertRaisesRegex(ValueError, "план изменен"),
        ):
            joint.main(Path(work) / "output")

    def test_horizon(self):
        table = joint.archive()
        self.assertEqual(len(table), 8)
        row = next(x for x in table if x["years"] == 50 and x["scope"] == "ALL")
        self.assertEqual(
            (row["months"], row["comparable"], row["transitions"]), (600, 562, 599)
        )
        self.assertEqual(row["x60_end_250"], 47)
        self.assertEqual((row["p_comparable"], row["x60_comparable"]), (277859, 254703))
        self.assertEqual(row["x60"] - row["h60"] - row["extra"], 4588)
