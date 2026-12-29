"""Авторские проверки протокола R85, только статические функции."""

from copy import deepcopy
from fractions import Fraction as Q
from hashlib import sha256
import json
from math import nextafter, inf
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))
import bound
import report
import run


def synthetic(neg):
    # При neg = -30/65536 обе границы в точности равны нулю
    row = [neg] + [172185 / 262144] * 8 + [0.] * 7
    return {"rows": [row] * 60, "sha256": "0" * 64}


def independent(matrix, variant):
    """Другой способ расчета через упорядоченные точные дроби и раздельные суммы."""
    means, values = [Q(0)] * 16, [Q(0)] * 16
    worst = Q(1)
    for row in matrix:
        z = [Q(r) for r in row]
        def extreme(choices):
            ordered = sorted(choices + [Q(0)] * 8, reverse=True)
            return (sum(ordered[:8]) / 10 if variant == "BOX" else 4 * ordered[0] / 5)
        worst = min(worst, (1 - extreme([-r for r in z])) * Q(24979, 25000))
        for i, ret in enumerate(z):
            rest = [r for j, r in enumerate(z) if j != i]
            den = 1 + extreme(rest) if ret < 0 else 1 - extreme([-r for r in rest])
            means[i] += ret
            values[i] += ret / den
    return worst, [(m/60, (v-m)/60, v/60 + Q(30, 99973)) for m, v in zip(means, values)]


def defined(matrix, variant):
    result = bound.estimate(matrix, variant)
    if result is None:
        raise AssertionError("log domain")
    return result


class Formula(unittest.TestCase):
    def test_strict_at_exact_boundary_and_adjacent_binary64(self):
        z = -30 / 65536
        q = dict(year="TEST", signal="TEST", model="B", active=[str(i) for i in range(16)])
        lo, hi = nextafter(z, -inf), nextafter(z, inf)
        for a, b, status in ((lo, lo, "STRICT"), (lo, z, "UNKNOWN"),
                             (z, z, "UNKNOWN"), (hi, lo, "UNKNOWN")):
            reply = bound._bounds(q, {"separate": synthetic(a), "once": synthetic(b)})
            for row in reply["rows"][:2]:
                self.assertEqual(row["status"], status)
                self.assertEqual(Q(row["upper"]) == 0, max(a, b) == z)
                self.assertEqual(Q(row["upper"]) < 0, max(a, b) < z)

    def test_support_ignores_negative_and_ninth(self):
        for v in bound.VARIANTS:
            self.assertEqual(bound.support([-7, -3, 0], v), 0)
        self.assertEqual(bound.support(list(range(-2, 10)), "BOX"), sum(range(2, 10)))
        self.assertEqual(bound.support(list(range(-2, 10)), "TOTAL"), 72)

    def test_full_floor_before_omission(self):
        for v in bound.VARIANTS:
            result = defined([[-1.] * 16] * 60, v)
            self.assertEqual(result["floor"], Q(24979, 125000))
        # Искусственная проверка за пределами допустимых исходных доходностей
        bad = [[-1.25] + [0.] * 15] * 60
        self.assertIsNone(bound.estimate(bad, "TOTAL"))
        self.assertGreater(defined(bad, "BOX")["floor"], 0)

    def test_unknown_when_only_total_lacks_proof(self):
        q = dict(year="TEST", signal="TEST", model="H", active=[str(i) for i in range(16)])
        out = synthetic(-1.25)
        out["rows"] = [[-1.25] + [0.] * 15] * 60
        rows = bound._bounds(q, dict(once=out, separate=synthetic(-.25)))["rows"]
        self.assertEqual(rows[1]["reason"], "LOG_DOMAIN_UNPROVED")
        self.assertEqual((rows[1]["upper"], rows[1]["status"]), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(rows[0]["status"], "STRICT")

    def test_negative_numerator_counterexample(self):
        row = [-.5, 1.] + [0.] * 14
        col = defined([row] * 60, "BOX")["columns"][0]
        self.assertEqual(col[2], Q(-5, 11) + Q(30, 99973))
        # ln(1-h) > -h/(1-h) и ln(1+u) <= u
        self.assertGreater(Q(-10, 21) - bound.F, Q(-1, 2) + bound.CAPITAL)

    def test_capital_not_constant_on_either_side(self):
        f, e, c, t = bound.F, Q(1, 4), Q(1, 2), Q(1, 10)
        self.assertEqual(bound.K, Q(15, 49988))
        self.assertEqual(bound.CAPITAL, Q(30, 99973))
        # Тождества для одной переменной при ненулевом e, без расчета решений
        for old, sign in ((0, 1), (c, -1)):
            removed = 1 - f * (old + e)
            a = (1 - f*e + sign*f*old) / (1 + sign*f*t)
            self.assertEqual(a + f*(e + abs(a*t - old)), 1)
            self.assertGreater(sign*(removed-a), 0)
            self.assertLessEqual(abs(removed-a), a*bound.K*t)

    def test_positive_denominator_and_both_variants(self):
        row = [.5, -.5] + [0.] * 14
        for v, expected in (("BOX", Q(10, 19)), ("TOTAL", Q(5, 6))):
            col = defined([row] * 60, v)["columns"][0]
            self.assertEqual(col[2] - bound.CAPITAL, expected)

    def test_outward_rounding(self):
        for x in (Q(-1, 3), Q(1, 3), Q(-2), Q(0), Q(-1, 10**55), Q(1, 10**55)):
            shown = Q(bound.ceiling(x))
            self.assertTrue(0 <= shown - x < Q(1, 10**40))
            self.assertEqual(x < 0, shown < 0)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.verify(ROOT)
        cls.entries = list(run.inputs(ROOT))
        cls.rows, cls.checks, cls.issues = run.collect(cls.entries)
        w, d = cls.entries[0]
        cls.first = run.request(w, "H", d["history"])

    def stopped(self, q):
        result = bound.analyze(q)
        self.assertEqual(set(result), {"status", "issues"})
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(all(i["key"] and i["reason"] for i in result["issues"]))

    def test_permutation_and_missing_key(self):
        q = deepcopy(self.first)
        q["active"] = q["active"][::-1]
        self.stopped(q)
        q["snapshot"]["forecast"]["ids"] = q["active"]
        self.stopped(q)
        q["active"].pop()
        self.stopped(q)
        self.stopped(dict(self.first, snapshot=None))

    def test_method_hash_and_calendar(self):
        self.stopped(dict(self.first, model="B"))
        self.stopped(dict(self.first, date="2019-01-02"))
        self.stopped(dict(self.first, schedule=self.entries[1][0]))
        self.stopped(dict(self.first, future=[]))
        for mode in bound.MODES:
            q = deepcopy(self.first)
            q["snapshot"]["matrix_sha256"][mode] = "0"*64
            self.stopped(q)
            del q["snapshot"]["matrix_sha256"][mode]
            self.stopped(q)

    def test_local_stop(self):
        w, data = self.entries[0]
        rows, checks, issues = run.collect([(w, {"history": data["history"]})])
        self.assertEqual((len(rows), len(checks), len(issues)), (32, 2, 1))
        self.assertTrue(all(r["model"] == "H" for r in rows))
        self.assertEqual(issues[0]["key"], "2019/2018-12-31/B")

    def test_no_disk_and_no_mutation(self):
        q = deepcopy(self.first)
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            result = bound.analyze(q)
        self.assertEqual(q, self.first)
        self.assertEqual(result["status"], "OK")
        json.dumps(result, allow_nan=False)

    def test_deleted_future_forecasts(self):
        for year in run.YEARS:
            past = [(w, d) for w, d in self.entries if w["year"] == year and int(w["slot"]) <= 9]
            last = past[-1][0]["signal"]
            rows, checks, issues = run.collect(list(reversed(past)))
            self.assertEqual(issues, [])
            for partial, full in ((rows, self.rows), (checks, self.checks)):
                self.assertEqual(partial, [r for r in full if r["year"] == year and r["signal"] <= last])

    def test_each_of_96_matrices_and_every_outward_bound(self):
        index = {(r["year"], r["signal"], r["model"], r["variant"], r["ordinal"]): r
                 for r in self.rows}
        floors = {(r["year"], r["signal"], r["model"], r["variant"]): r for r in self.checks}
        self.assertEqual(len(index), 1536)
        for w, snapshots in self.entries:
            for model, method in bound.METHOD.items():
                snap = snapshots[method]
                matrices = bound._snapshot(run.request(w, model, snap))
                for mode, value in matrices.items():
                    raw = b"".join(struct.pack("<d", x) for row in value["rows"] for x in row)
                    digest = sha256(raw).hexdigest()
                    self.assertEqual(digest, snap["matrix_sha256"][mode])
                    for v in bound.VARIANTS:
                        key = (w["year"], w["signal"], model, v)
                        floor, stats = independent(value["rows"], v)
                        self.assertEqual(floor, Q(floors[key]["floor_" + mode]))
                        for ordinal, actual in enumerate(stats, 1):
                            row = index[key + (ordinal,)]
                            self.assertEqual(row["security_id"], snap["forecast"]["ids"][ordinal-1])
                            self.assertEqual(row[mode + "_sha256"], digest)
                            for col, exact in zip(("mean_", "correction_", "upper_"), actual):
                                self.assertTrue(0 <= Q(row[col+mode]) - exact < Q(1, 10**40))
                            self.assertGreaterEqual(actual[1], 0)
                            self.assertEqual(Q(row["upper"]), max(Q(row["upper_"+m]) for m in bound.MODES))
                            self.assertEqual(row["status"] == "STRICT", Q(row["upper"]) < 0)

    def test_comparison_and_example(self):
        self.assertFalse(self.issues)
        pairs, dates = report.compare(self.rows)
        summary = report.describe(self.rows, self.checks, pairs, dates)
        self.assertEqual((len(pairs), len(dates)), (768, 48))
        self.assertEqual((summary["tighter"], summary["new_strict"]), (768, 13))
        self.assertEqual(summary["mode_sign_disagreements"], 0)
        for y, box, total in (("2019", 28, 19), ("2021", 12, 8)):
            s = summary["by_year"][y]
            self.assertEqual(s["B"]["strict"], {"BOX": box, "TOTAL": total})
            self.assertEqual(s["H"]["strict"], {"BOX": 0, "TOTAL": 0})
            self.assertEqual(s["matched"]["BOX"]["only_B"], box)
        w = summary["mean_example"]
        self.assertTrue(Q(w["mean"]) + bound.CAPITAL < 0 < Q(w["BOX"]))
        self.assertIn(w["security_id"], report.section(summary))
        with self.assertRaises(ValueError):
            report.compare(self.rows[:-1] + self.rows[:1])

    def test_integrity_stop_has_no_partial_comparison(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "incomplete"
            with patch.object(run, "verify", side_effect=ValueError("signals_2019.json")):
                self.assertEqual(run.build(ROOT, out), "STOP")
            self.assertEqual(run.read_rows(out / "bounds.csv"), [])
            self.assertEqual(run.read_rows(out / "issues.csv")[0]["reason"], "INPUT_INTEGRITY")
            self.assertFalse((out / "pairs.csv").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
