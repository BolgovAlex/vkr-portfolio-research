"""Проверки независимости срезов, ступеней округления и финансирования"""

from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kelly import target
from run import signals, summary
from study import CLAIM, OLD, budget, evaluate, snapshot, thresholds
from tables import build, micro


class SampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = signals(HERE.parents[4])
        cls.data = build(cls.rows)
        cls.info = summary(cls.rows, cls.data)

    def test_isolation_and_monthly_reset(self):
        self.assertEqual(len(self.rows), 300)
        self.assertEqual(len(self.data["targets"]), 2400)
        self.assertEqual(len(self.data["transitions"]), 2400)
        for signal in reversed(self.rows):
            self.assertEqual(set(signal), {"month", "mark_a", "mark_b", "h", "b"})
            for model in ("H", "B"):
                original = signal.copy()
                outcomes = {**signal, "price_a": None, "unit_b": -1, "close_a": 1}
                fresh = evaluate(outcomes, model)[0]
                self.assertEqual(signal, original)
                saved = [t for t in self.data["targets"] if t["month"] == signal["month"]
                         and t["model"] == model]
                self.assertEqual(fresh, saved)
                for r in saved:
                    self.assertEqual(micro(r["cash_usd"]), 90_000_000_000)
                    self.assertEqual(micro(r["nav_usd"]), 90_000_000_000 + 10_000_000*r["mark_a"]
                                     + (CLAIM if r["mode"].endswith("claim") else 0))

    def test_all_residuals_and_weights(self):
        for r in self.data["targets"]:
            nav = micro(r["nav_usd"])
            loss = 0
            for i, leg in enumerate("ab"):
                unit = 10000*r["mark_" + leg]
                code = r["codes"][i]
                ideal = {"N": min(nav//10, OLD[i]*unit), "U": nav//10, "D": 0}[code]
                count, gap = divmod(ideal, unit)
                self.assertEqual(count, r["target_" + leg])
                self.assertEqual(gap, micro(r["loss_usd_" + leg]))
                self.assertEqual(ideal, micro(r["ideal_usd_" + leg]))
                self.assertEqual(r["weight_" + leg], format(Q(count * unit, nav), ".10f"))
                loss += gap
            self.assertEqual(loss, micro(r["loss_usd_total"]))
            self.assertEqual(r["loss_bp_total"], format(Q(10000*loss, nav), ".10f"))
            if r["mode"] == "fixed":
                self.assertEqual(loss, 0)

    def test_price_and_claim_effects(self):
        for model, p, k, joint, switch in (("H", 220, 225, 24, 5), ("B", 218, 223, 26, 4)):
            tables = self.info["models"][model]
            self.assertEqual(tables["marks"]["changed"], p)
            r = tables["claim"]
            self.assertEqual((r["changed"], r["both"], r["side_changes"]), (k, joint, switch))
            self.assertEqual((r["up_a"], r["up_b"], r["down_a"], r["down_b"]), (149, 100, 0, 0))
            self.assertEqual(tables["fixed_claim"]["changed"], 200)
        for row in self.data["transitions"]:
            for leg in "ab":
                v = {field: micro(row[field + "_usd_" + leg]) for field in
                     ("nav_effect", "weight_effect", "rounding_effect", "delta_value", "delta_ideal")}
                self.assertEqual(v["delta_ideal"], v["nav_effect"] + v["weight_effect"])
                self.assertEqual(v["delta_value"], v["delta_ideal"] + v["rounding_effect"])
                if row["comparison"] == "claim":
                    delta = row["dq_" + leg]
                    self.assertGreaterEqual(delta, 0)
                    self.assertEqual(v["delta_ideal"], CLAIM//10 if delta else 0)
                    if delta:
                        self.assertFalse(row["weight_changed_" + leg])

    def test_all_thresholds_one_micro_below_and_at(self):
        # Проверяем аналитические границы, включая все совпадения, без поиска
        first, lots = Counter(), Counter()
        for r in self.data["thresholds"]:
            base = micro(r["nav0_usd"])
            marks = (r["mark_a"], r["mark_b"])
            codes = r["codes"]
            found = []
            for i, leg in enumerate("ab"):
                q0, q1 = r["from_" + leg], r["to_" + leg]
                if not r["first_" + leg + "_usd"]:
                    self.assertTrue(codes[i] == "D" or (codes[i] == "N" and q0 == OLD[i]))
                    self.assertEqual(q0, q1)
                    continue
                start = micro(r["first_" + leg + "_usd"])
                found.append(start)
                self.assertTrue(0 < start <= CLAIM)
                for k, q in enumerate(range(q0 + 1, q1 + 1)):
                    step = start + k * marks[i] * 100000
                    self.assertLessEqual(step, CLAIM)
                    self.assertEqual(target(base + step - 1, OLD, codes, marks)[i], q - 1)
                    self.assertEqual(target(base + step, OLD, codes, marks)[i], q)
                    lots[step, r["model"], leg] += 1
            if found:
                self.assertEqual(micro(r["first_usd"]), min(found))
                first[min(found), r["model"]] += 1
                self.assertEqual((r["before_a"], r["before_b"]), (r["from_a"], r["from_b"]))
            else:
                self.assertEqual(r["first_usd"], "")
        self.assertEqual(sum(lots.values()), 1657)
        self.assertEqual(sum(first.values()), 448)
        self.assertEqual({micro(r["claim_usd"]) for r in self.data["curve"]},
                         {0, CLAIM, *(step for step, model, leg in lots)})
        totals = Counter()
        for r in self.data["curve"]:
            step = micro(r["claim_usd"])
            for model in ("H", "B"):
                totals[model] += first[step, model]
                self.assertEqual(r["changed_" + model.lower()], totals[model])
                for leg in "ab":
                    totals[model, leg] += lots[step, model, leg]
                    self.assertEqual(r[f"lots_{model.lower()}_{leg}"], totals[model, leg])
        self.assertEqual((min(s for s, m in first), max(s for s, m in first)), (500000, 223500000))

    def test_first_and_all_maxima(self):
        events = self.data["thresholds"]
        first = [(r["month"], r["model"], r["first_usd"]) for r in events if r["is_first"]]
        self.assertEqual(first, [("1997-01", "H", "100.000000"), ("1997-01", "B", "200.000000")])
        self.assertEqual(max(r["l1"] for r in events), 7)
        self.assertEqual(Counter(r["model"] for r in events if r["max_l1"]), {"H": 2, "B": 10})
        for r in events:
            self.assertEqual(r["max_l1"], int(r["l1"] == 7))
        # Равные пороги двух бумаг не требуют порядка обхода
        base = snapshot((1000, 1000), "UU")
        later = snapshot((1000, 1000), "UU", CLAIM)
        self.assertEqual(thresholds(base, later, "UU")["first_leg"], "A+B")

    def test_funding_separate_from_nav(self):
        needs = [Decimal(r["buy_need_usd"]) for r in self.data["targets"]]
        self.assertEqual(max(needs), Decimal("10239.170830"))
        self.assertTrue(all(r["funded"] for r in self.data["targets"]))
        self.assertEqual(budget((0, 0), OLD, (1000, 2000)), 0)
        self.assertEqual(budget((0, 1), OLD, (1000, 2000)), 2002*10003)
        ex = self.info["small_cash_control"]
        self.assertEqual((ex["target_a"], ex["affordable_a"]), (4, 1))
        self.assertEqual(micro(ex["need_usd"]), 40_052_012)
        cap = target(1_000_000_000, (0, 0), "UD", (1000, 2000))
        without = target(900_000_000, (0, 0), "UD", (1000, 2000))
        self.assertEqual((cap, without), ((10, 0), (9, 0)))
