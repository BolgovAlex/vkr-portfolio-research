"""Проверки запретов, знаков, разложения и воспроизводимого вывода R79"""

import hashlib
import math
import struct
import sys
import unittest
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run
import report


class Inputs(unittest.TestCase):
    def setUp(self):
        self.rows = [["2020-01-31", "history", "once", str(k)] + ["0"]*16 for k in range(1, 61)]
        self.checksum = hashlib.sha256(struct.pack("<960d", *([0]*960))).hexdigest()

    def parse(self):
        return run.matrix(self.rows, "2020-01-31", "history", "once", self.checksum)

    def test_hash_and_small_change(self):
        self.assertEqual(self.parse(), ((Q(0),)*16,)*60)
        self.rows[0][5] = "1e-100"
        with self.assertRaisesRegex(ValueError, "STOP .*binary64"):
            self.parse()

    def test_missing_scenario(self):
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "UNKNOWN 2020-01-31/history/once"):
            self.parse()

    def test_wrong_order_key_repeat_shape(self):
        saved = self.rows[1]
        for j, v in enumerate(("2020-02-01", "boosted_market", "separate", "1")):
            self.rows[1] = saved.copy()
            self.rows[1][j] = v
            with self.assertRaisesRegex(ValueError, "STOP .*/2 порядок"):
                self.parse()
        self.rows[1] = saved[:-1]
        with self.assertRaisesRegex(ValueError, "STOP .*/2 порядок"):
            self.parse()

    def test_non_numeric_and_lower_bound(self):
        for v in ("NaN", "inf", "-Infinity", "-1.00001", "", "x"):
            self.rows[8][-1] = v
            with self.assertRaisesRegex(ValueError, "STOP .*/9"):
                self.parse()


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.enterContext(localcontext()).prec = 90

    def test_offsetting_equal_multipliers(self):
        h = (Q(1, 4),)*16
        b = (Q(1, 2), Q(0), *h[2:])
        x, y, log, slope, parts, error = run.scenario(h, b)
        self.assertEqual(x, Q(6, 5))
        self.assertEqual(y, x)
        self.assertEqual(log, 0)
        self.assertEqual(slope, D(5)/6)
        self.assertGreater(parts[0], 0)
        self.assertEqual(parts[0], -parts[1])
        self.assertEqual(error, 0)

    def test_minimum_and_flat(self):
        r = (Q(-1),)*16
        item = run.single_signal(("test", "flat"), run.FIELDS, [r]*60, [r]*60, "once")
        t = item["stats"]
        self.assertEqual(t["mean_G_H"], D("0.2"))
        self.assertEqual(t["agreement"], "BOTH_ZERO")
        self.assertEqual(t["equal_scenarios"], 60)
        self.assertIsNone(t["cancel_share"])
        self.assertIsNone(t["top_bp"])
        self.assertIsNone(t["bottom_bp"])
        with self.assertRaisesRegex(ValueError, "STOP"):
            run.secant(Q(0), Q(1))

    def test_near_one(self):
        for s in (-1, 1):
            q = Q(1)+Q(s, 10**120)
            self.assertEqual(float(q), 1.0)
            value, slope = run.secant(Q(1), q)
            self.assertEqual(run.sign(value), s)
            self.assertLess(abs(slope-1), D("1e-85"))

    def test_opposite_and_zero_signs(self):
        # Средний множитель B выше единицы, произведение двух множителей ниже единицы
        h = (Q(0),)*16
        b1, b2 = (Q(-1, 2),)*16, (Q(5, 8),)*16
        r = run.single_signal(("test", "opposite"), run.FIELDS, [h]*60, [b1, b2]*30, "once")
        self.assertEqual(r["exact_simple"], 500)
        self.assertEqual(r["product_ratio"], Q(9, 10)**30)
        self.assertEqual(r["stats"]["agreement"], "OPPOSITE")
        self.assertEqual(run.agreement(0, 1), "SIMPLE_ZERO")
        self.assertEqual(run.agreement(-1, 0), "LOG_ZERO")
        self.assertEqual(run.agreement(-1, -1), "SAME")


class Forecast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = run.partition(HERE.parents[4])
        cls.out = run.analyze(cls.inputs)
        cls.summary = cls.out["summary"]

    def setUp(self):
        self.enterContext(localcontext()).prec = 110

    def close(self, a, b):
        self.assertLess(abs(a-b), D("1e-75"))

    def test_series_and_keys(self):
        self.assertEqual(len(self.inputs), 36)
        self.assertEqual(sum(len(mat) for _, mat in self.inputs.values()), 144)
        for label, count in (("dates", 72), ("scenarios", 4320), ("assets", 1152), ("modes", 36)):
            self.assertEqual(len(self.out[label]), count)
        self.assertEqual({(d["year"], d["signal"]) for d in self.out["dates"] if d["replaced"]},
                         {run.SPECIAL})
        self.assertEqual(self.summary["market_outcome"], "UNKNOWN")
        self.assertEqual(self.summary["market_experiment"], "STOP")

    def test_isolation(self):
        checks = self.out["isolation"]
        self.assertEqual(len(checks), 72)
        self.assertEqual(sum(r["future_records"] > 0 for r in checks), 70)
        self.assertTrue(all(r["singleton_equal"] and r["future_mask_equal"] for r in checks))
        key = list(self.inputs)[11]
        # Подменяем все будущие записи действительной матрицей другой даты
        changed = {k: (v if k <= key else self.inputs[min(self.inputs)]) for k, v in self.inputs.items()}
        for mode in run.MODES:
            self.assertEqual(run.evaluate_at(changed, key, mode), run.evaluate_at(self.inputs, key, mode))

    def test_direct_logarithms_and_contributions(self):
        # Независимый расчет в десятичных числах, логарифмы до вычитания
        for i, t in enumerate(self.out["dates"]):
            key, m = (t["year"], t["signal"]), t["mode"]
            names, inputs = self.inputs[key]
            h, b = inputs["history", m], inputs["boosted_market", m]
            parts = [D(0)]*16
            log_h = log_b = simple = D(0)
            for k, row in enumerate(self.out["scenarios"][i*60:i*60+60]):
                self.assertEqual((row["year"], row["signal"], row["mode"], row["scenario"]), (*key, m, k+1))
                x = [D.from_float(float(v)) for v in h[k]]
                y = [D.from_float(float(v)) for v in b[k]]
                gh, gb = (D("0.2")+sum((1+v for v in data), D(0))/20 for data in (x, y))
                self.assertEqual((Q(row["G_H"]), Q(row["G_B"])), (Q(gh), Q(gb)))
                lh, lb = gh.ln(), gb.ln()
                self.close((lb-lh)*10000, row["log_bp"])
                log_h += lh
                log_b += lb
                simple += gb-gh
                slope = (lb-lh)/(gb-gh) if gb != gh else 1/gh
                for j, (a, z) in enumerate(zip(x, y)):
                    value = slope*(z-a)*500
                    parts[j] += value
                    self.close(value, row[f"c{j+1:02}_bp"])
            self.close(t["H_log_bp"], log_h*10000/60)
            self.close(t["B_log_bp"], log_b*10000/60)
            self.close(t["log_bp"], (log_b-log_h)*10000/60)
            self.close(t["simple_bp"], simple*10000/60)
            group = self.out["assets"][i*16:i*16+16]
            self.assertEqual(tuple(a["security_id"] for a in group), names)
            for a, part in zip(group, parts):
                self.close(a["log_contribution_bp"], part/60)
            self.close(sum(a["simple_contribution_bp"] for a in group), t["simple_bp"])
            self.close(sum(parts)/60, t["log_bp"])
            self.close(sum(map(abs, parts))/60, t["gross_bp"])
            self.close(t["gross_bp"]-abs(t["log_bp"]), t["cancelled_bp"])
            self.close(t["H_simple_minus_log_bp"]-t["B_simple_minus_log_bp"], t["log_minus_simple_bp"])

    def test_exact_signs(self):
        for i, (row, proof) in enumerate(zip(self.out["dates"], self.out["signs"], strict=True)):
            data = self.out["scenarios"][i*60:i*60+60]
            product = math.prod(Q(d["G_B"])/Q(d["G_H"]) for d in data)
            diff = sum(Q(d["G_B"])-Q(d["G_H"]) for d in data)*Q(10000, 60)
            self.assertEqual(product, Q(proof["product_G_B_over_G_H"]))
            self.assertEqual(diff, Q(proof["simple_bp_exact"]))
            self.assertEqual(row["log_sign"], (product > 1)-(product < 1))
            self.assertEqual(row["simple_sign"], (diff > 0)-(diff < 0))
            self.assertEqual(row["agreement"], "SAME")

    def test_calendar_means_and_exclusion(self):
        for r in self.summary["groups"]+self.summary["exclusion"]:
            dates = [d for d in self.out["dates"] if d["mode"] == r["mode"]
                     and r["period"] in ("ALL", d["year"]) and d["signal"] != r["omitted"]]
            self.assertEqual(len(dates), r["dates"])
            for field in ("simple_bp", "log_bp", "H_log_bp", "B_log_bp"):
                self.close(sum(d[field] for d in dates)/len(dates), r[field])
            self.assertEqual(r["log_positive"], {"ALL": 7, "2019": 3, "2020": 4, "2021": 0}[r["period"]])
            self.assertEqual(r["opposite"], 0)
            self.assertEqual(r["same_nonzero"], len(dates))
            if r["omitted"]:
                self.assertEqual(r["omitted"], "2021-08-31")
                self.assertEqual(r["change_log_bp"] > 0, r["period"] == "ALL")
                excluded = next(d for d in self.out["dates"] if d["mode"] == r["mode"] and d["replaced"])
                self.close(r["change_log_bp"], (r["log_bp"]-excluded["log_bp"])/(len(dates)+1))

    def test_modes_extremes_and_interpretation(self):
        for r in self.summary["extremes"]:
            self.assertEqual(r["largest_gap"]["signal"], "2020-03-31")
            self.assertEqual(r["strongest_positive"]["top_id"], "CUSIP.61174X109")
            self.assertEqual(r["strongest_negative"]["bottom_id"], "CUSIP.30040W108")
            self.assertEqual(r["most_cancelled"]["signal"], "2019-05-31")
            self.assertEqual(r["closest_log"]["signal"], r["closest_simple"]["signal"])
            self.assertEqual(report.ru(r["most_cancelled"]["cancel_share"]*100), "86,44")
        for r in self.summary["mode_comparison"].values():
            self.assertTrue(D("1e-14") < r["max_abs_bp"] < D("1.4e-14"))
            self.assertEqual(r["sign_changes"], 0)
        self.assertEqual(self.summary["equal_multipliers"], 0)
        self.assertLess(D(self.summary["max_abs_identity_residual_bp"]), D("1e-75"))

    def test_figure_and_text(self):
        svg = ElementTree.fromstring(report.figure(self.out))
        self.assertEqual(svg.attrib["viewBox"], "0 0 1180 720")
        labels = list(svg.itertext())
        for a in self.out["assets"]:
            if a["signal"] == "2019-05-31" and a["mode"] == "once":
                self.assertIn(a["security_id"].removeprefix("CUSIP."), labels)
        text = report.section(self.out)
        for token in ("29,377", "17,789", "86,44%", "7/36", "−28,2137", "−76,2873", "(figure.svg)"):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
