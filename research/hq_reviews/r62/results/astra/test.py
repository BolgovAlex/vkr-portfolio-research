"""Авторские проверки без обращения к движку или будущему рынку"""
import hashlib
import itertools
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction as Q
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as a
import run
import synthetic as toy

ROOT = HERE.parents[4]
FIXED = ROOT / run.STUDY / "fixed"


def direct(y, q, t):
    return max(t * (y - q), (t - 1) * (y - q))


class Mathematics(unittest.TestCase):
    def test_partition_both_directions_and_ties(self):
        grid = [Q(x, 4) for x in range(-4, 5)]
        for t in (Q(1, 20), Q(1, 2), Q(19, 20)):
            for y, h, b in itertools.product(grid, repeat=3):
                r = a.parts(y, h, b, t)
                self.assertEqual(r["delta"], direct(y, b, t) - direct(y, h, t))
                self.assertEqual(r["delta"], r["symmetric"] + r["asymmetry"])
                if y in (h, b):
                    self.assertEqual(r["zone"], "between")

    def test_joint_nodes_grid_and_signed_coefficients(self):
        cases = [((-8, -2, 1), (-4, -1, 2)), ((-3, 0, 3), (-2, -2, 2)),
                 ((-2, 0, 1), (-2, 0, 1)), ((-6, -6, -5), (-9, -7, -4))]
        for h, b in cases:
            row = {"y_exact": ""}
            for model, values in (("history", h), ("boosted_market", b)):
                for tag, v in zip(a.LEVELS, values):
                    row[model + "_q" + tag] = str(Q(v, 4))
            _, _, lo, hi = a.score(row)
            values = []
            for y in [Q(i, 20) for i in range(-20, 41)] + [Q(10**6)]:
                values.append(sum(direct(y, Q(x, 4), t) - direct(y, Q(z, 4), t)
                                  for x, z, t in zip(b, h, [Q(1, 20), Q(1, 2), Q(19, 20)])) / 3)
            for c in (Q(-3, 7), Q(0), Q(1, 4)):
                self.assertEqual(a.scale(c, lo, hi), (min(c * v for v in values), max(c * v for v in values)))

    def test_mechanism_and_bounds(self):
        data = run.equal_weight()
        self.assertEqual(len(data["detail"]), 174 * 3)
        self.assertEqual([r["entry"] for r in data["missing"]], ["2020-06-01", "2020-10-01"])
        total = data["equal"][-1]
        for field in ("lower_bp", "upper_bp"):
            self.assertEqual(total[field], sum(r[field] for r in data["equal"][:-1]) / 11)
        self.assertLess(total["upper_bp"], 0)
        zones = [r for r in data["zones"] if r["entry"] == "2020-04-01" and r["zone"] != "all"]
        self.assertEqual([r["n"] for r in zones if r["level"] == "95"], [9, 6, 1])
        self.assertEqual([r["n"] for r in zones if r["level"] == "05"], [0, 0, 16])
        self.assertEqual(format(sum(r["contribution_bp"] for r in zones), ".6f"), "-8.324423")
        for r in data["zones"]:
            self.assertEqual(r["abs_change_bp"], 2 * r["symmetric_bp"])
            self.assertEqual(r["contribution_bp"], r["symmetric_bp"] + r["asymmetry_bp"])
            self.assertEqual(r["up"] + r["down"] + r["unchanged"], r["n"])


class Slices(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.folder = Path(place.name)
        toy.fixture(self.folder)
        self.enterContext(patch.object(a, "PANEL", self.folder / "toy.csv"))

    def read(self, end: str | None = a.LIMIT):
        result = a.analyze(self.folder, end)
        json.dumps(result, allow_nan=False)
        self.assertEqual(set(result), {"status", "end", "issues", "summary", "rows"})
        self.assertTrue(all(i["key"] and i["reason"] for i in result["issues"]))
        return result

    def change(self, table, function):
        path = self.folder / (table + ".csv")
        rows = list(a.records(path))
        function(rows)
        toy.save(path, rows)

    def test_annual_common_outcomes_and_inactive(self):
        r = self.read()
        self.assertEqual((r["status"], r["end"], r["summary"]["intervals"]), ("UNKNOWN", a.LIMIT, 11))
        e = r["summary"]["effects"]
        for basis, bound in {"B": 150, "H": 150, "B-H": 100, "H-M": 0, "B-M": 100}.items():
            self.assertEqual(Q(e[basis]["lower_bp_exact"]), Q(-bound, 11))
            self.assertEqual(Q(e[basis]["upper_bp_exact"]), Q(bound, 11))
        self.assertIsNone(e["B"]["delta_bp"])
        self.assertEqual(Q(e["H-M"]["delta_bp"]), 0)
        self.assertTrue(r["rows"]["inactive"])
        for c in r["rows"]["coverage"]:
            self.assertAlmostEqual(float(c["inactive"]) + float(c["active"]), 0.3)
            self.assertAlmostEqual(float(c["covered"]) + float(c["outside"]), 1.0)
        self.assertTrue(all(r["summary"]["coverage"][m]["unlabelled"] != "0.0000000000000000"
                            for m in a.BOOKS))

    def test_zero_weight_does_not_block(self):
        def remove(rows):
            for r in rows:
                r["security_id"] = "OLD_" + r["security_id"]
        self.change("positions", remove)
        r = self.read()
        self.assertEqual((r["status"], r["issues"]), ("OK", []))
        self.assertEqual(Q(r["summary"]["effects"]["B"]["delta_bp"]), 0)
        self.assertTrue(all(Q(v["inactive"]) == Q(3, 10) for v in r["summary"]["coverage"].values()))

    def test_short_prefix_uses_no_future_values(self):
        (self.folder / "toy.csv").rename(self.folder / "hidden.csv")
        with patch.object(a, "PANEL", self.folder / "absent.csv"):
            r = self.read("2020-01-31")
        self.assertEqual((r["status"], r["summary"]["intervals"]), ("OK", 0))
        (self.folder / "hidden.csv").rename(self.folder / "toy.csv")
        before = self.read("2020-02-28")
        self.change("toy", lambda rows: rows[16].update(y_exact="bad"))
        self.change("positions", lambda rows: rows.append(dict(rows[-1], shares="bad")))
        self.change("daily", lambda rows: rows.append(dict(rows[-1], nav="bad")))
        self.assertEqual(self.read("2020-02-28"), before)

    def test_common_prefix_stops_before_missing_book(self):
        self.change("daily", lambda rows: rows.remove(next(r for r in rows
                        if r["model"] == "M" and r["date"] == "2020-03-02")))
        r = self.read()
        self.assertEqual((r["status"], r["end"], r["summary"]["intervals"]), ("UNKNOWN", "2020-02-28", 1))
        self.assertEqual(r["issues"][0], dict(key="M/2020-03-02", reason="MISSING_DAILY"))

    def test_duplicate_day_and_holding(self):
        self.change("positions", lambda rows: rows.append(rows[2].copy()))
        r = self.read()
        self.assertEqual((r["status"], r["end"]), ("STOP", a.START))
        self.change("daily", lambda rows: rows.append(rows[0].copy()))
        r = self.read()
        self.assertEqual((r["status"], r["end"]), ("STOP", None))

    def test_price_gap_and_nav_conflict(self):
        self.change("positions", lambda rows: rows[2].update(cents=""))
        r = self.read()
        self.assertEqual((r["status"], r["end"]), ("UNKNOWN", a.START))
        self.assertEqual(r["issues"][0]["reason"], "MISSING_cents")
        self.change("daily", lambda rows: rows[1].update(nav="250"))
        r = self.read()
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "BALANCE"))

    def test_omitted_held_row(self):
        self.change("positions", lambda rows: rows.pop(2))
        r = self.read()
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("UNKNOWN", "MISSING_POSITION_OR_VALUE"))

    def test_invalid_date_and_no_fallback(self):
        for end in ("2020-12-31", "2020-02-01", "2019-12-30", "2020-02-30", None):
            self.assertEqual(self.read(end)["status"], "STOP")
        (self.folder / "daily.csv").unlink()
        r = self.read()
        self.assertEqual((r["status"], r["end"]), ("UNKNOWN", None))


class Development(unittest.TestCase):
    def test_calendar_boundaries(self):
        for day, n in [(a.START, 0), ("2020-01-02", 0), ("2020-01-31", 0), ("2020-02-03", 1),
                       ("2020-02-28", 1), ("2020-03-02", 2), ("2020-03-31", 2)]:
            answer = a.analyze(FIXED, day)
            self.assertEqual((answer["status"], answer["end"], answer["summary"]["intervals"]), ("OK", day, n))
            self.assertEqual(len(answer["rows"]["assets"]), n * 16 * 3)
        extra = a.analyze(FIXED, "2020-04-01")
        self.assertEqual((extra["status"], extra["end"]), ("UNKNOWN", "2020-03-31"))

    def test_independent_weights_prices_and_signed_effects(self):
        end = "2020-03-31"
        observed = a.analyze(FIXED, end)
        self.assertEqual(observed["rows"]["inactive"], [])
        nav = {(r["date"], r["model"]): int(r["nav"]) for r in a.records(FIXED / "daily.csv")}
        positions = {(r["date"], r["model"], r["security_id"]): int(r["shares"]) * int(r["cents"])
                     for r in a.records(FIXED / "positions.csv")}
        totals = {m: [Q(), Q()] for m in (*a.BOOKS, "EQUAL")}
        for block in a.frames(a.calendar(end)[1]):
            for row in block:
                y = Q(row["y_exact"])
                for model in totals:
                    pos = positions.get((row["entry"], model, row["security_id"]), 0)
                    weight = Q(1, 16) if model == "EQUAL" else Q(pos * 10000, nav[row["entry"], model])
                    for j, prefix in enumerate(("history", "boosted_market")):
                        for k in ("05", "50", "95"):
                            val = direct(y, Q(row[prefix + "_q" + k]), Q(int(k), 100))
                            totals[model][j] += weight * val * 10000 / 6
        expected = {m: b - h for m, (h, b) in totals.items()}
        for left, right in a.PAIRS:
            expected[left + "-" + right] = expected[left] - expected[right]
        for name, effect in observed["summary"]["effects"].items():
            self.assertEqual(Q(effect["lower_bp_exact"]), expected[name])
            self.assertEqual(Q(effect["upper_bp_exact"]), expected[name])
            if name in totals:
                for i, key in enumerate(("history_bp", "boosted_bp")):
                    self.assertEqual(effect[key], format(totals[name][i], ".16f"))
        for contrast, row in observed["summary"]["composition"].items():
            x, y = contrast.split("-")
            total = expected[x] - expected[y]
            self.assertEqual(row["total_lower_bp"], format(total, ".16f"))
            self.assertLess(abs(total - Q(row["scale_lower_bp"]) - Q(row["selection_lower_bp"])), Q(1, 10**15))

    def test_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "check"
            run.run(ROOT, out)
            doc = json.loads((out / "summary.json").read_text())
            self.assertEqual(doc["annual"]["used"], 0)
            self.assertEqual(doc["annual"]["status"], "STOP")
            self.assertEqual(doc["quarter"]["status"], "OK")
            self.assertEqual(json.loads((out / "synthetic.json").read_text())["scope"], "SYNTHETIC_ONLY")
            self.assertIn("(figure.svg)", (out / "section.md").read_text())
            self.assertEqual(ET.parse(out / "figure.svg").getroot().get("viewBox"), "0 0 1180 752")
            hashes = (out / "sha256.txt").read_text().splitlines()
            self.assertEqual(len(hashes), len(list(out.iterdir())) - 1)
            for record in hashes:
                sha, name = record.split()
                self.assertEqual(hashlib.sha256((out / name).read_bytes()).hexdigest(), sha)
            with self.assertRaises(a.Problem):
                run.run(ROOT, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
