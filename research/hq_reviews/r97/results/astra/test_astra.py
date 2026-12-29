"""Границы лотов на сохраненных данных и отдельные пары вымышленных сигналов"""

import copy
import csv
from fractions import Fraction as Q
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from astra_cells import CENT, USD, check_envelope, confirmed, Issue
import impact
import run


def small(navs, model="B", exit_first=False) -> dict:
    """Два независимых среза без программы перехода. На потолках только покупки"""
    days, lots = [], []
    dates = [("2021-01-29", "2021-02-01"), ("2021-02-26", "2021-03-01")]
    for i, v in enumerate(navs):
        signal, close = dates[i]
        days.append(dict(date=close, signal=signal))
        held_out = int(i == 0 and exit_first)
        mark = 1000
        # 10T + 3/10000 (4T + D) = V
        t = Q(v-held_out*3*mark, 1)/Q("10.0012")
        a = 10*t/v
        top = {"H": [(2, 3, 4, 17), (3, 4, 5, 1)],
               "B": [(3, 4, 5, 6), (4, 5, 6, 7)]}[model][i]
        for j in range(1, 18):
            outside = j == i+1
            if outside and not held_out:
                continue
            held = int(outside)
            target = t//(mark*CENT) if j in top else 0
            lots.append(dict(signal=signal, date=close, security_id=f"CUSIP.ZZ{j:07d}",
                             mark_cents=mark, nav_micro=v, capital=str(a), held=held,
                             target=target, desired=target-held, submitted=0, filled=0,
                             forced=int(outside)))
    return dict(year="2021", model=model, synthetic=True, through=days[-1]["date"],
                daily=days, lots=lots, orders=[], claims=[])


def cut(path, n) -> dict:
    """Чтение короткого префикса уже сохраненного контроля"""
    end = path["daily"][n-1]["date"] if n else f"{int(path['year'])-1}-12-31"
    return dict(path, through=end, daily=path["daily"][:n],
                lots=[r for r in path["lots"] if r["date"] <= end],
                orders=[r for r in path["orders"] if r["date"] <= end],
                claims=[dict(r, pay_close=None if (r["pay_close"] or "") > end else r["pay_close"])
                        for r in path["claims"] if r["origin"] <= end])


def control(name):
    path = "research/hq_reviews/r97/shared/" + name + ".json"
    return json.loads(run.checked(ROOT, path, run.inputs(ROOT)[path]))


class Adapter(unittest.TestCase):
    # Точная денежная цель 1000 акций по 10 USD при четырех покупках
    v = 100_012*USD

    def reject(self, base, changed, status):
        result = impact.analyze(base, changed)
        self.assertEqual(result["status"], status)
        self.assertTrue(result["issues"][0]["key"])
        self.assertTrue(result["issues"][0]["reason"])

    def test_import_and_short_prefix(self):
        spec = importlib.util.spec_from_file_location("r97_astra_impact", HERE/"impact.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        self.addCleanup(sys.modules.pop, spec.name)
        spec.loader.exec_module(mod)
        for name in ("2019_B", "2021_H"):
            path = control(name)
            n = next(i for i, d in enumerate(path["daily"], 1) if d["date"] == path["lots"][16]["signal"])
            x = cut(path, n)
            y = copy.deepcopy(x)
            y["daily"][-1]["nav_micro"] -= 1
            y["lots"].reverse()
            original = copy.deepcopy(y)
            report = mod.analyze(x, y)
            self.assertEqual(report["status"], "OK")
            self.assertEqual(report["totals"]["confirmed_signals"], 1)
            self.assertIsNone(report["totals"]["first_nav_signal"])
            self.assertIsNone(report["totals"]["first_target_signal"])
            self.assertEqual(len(report["rows"]), 16)
            self.assertEqual(y, original)
            self.assertEqual(json.loads(json.dumps(report)), report)

    def test_no_transition(self):
        x = cut(control("2019_H"), 0)
        self.reject(x, copy.deepcopy(x), "UNKNOWN")

    def test_first_signal_can_lag(self):
        for model in ("H", "B"):
            x = small([self.v+1, self.v], model)
            y = small([self.v, self.v-1], model)
            report = impact.analyze(x, y)
            t = report["totals"]
            self.assertEqual(t["changed_targets"], 4)
            self.assertEqual(t["first_nav_signal"], "2021-01-29")
            self.assertEqual(t["first_target_signal"], "2021-02-26")
            self.assertEqual(t["lag_signals"], 1)
            self.assertEqual(t["nav_changed_same_targets"], 1)
            self.assertEqual(sum(r["first_for_security"] for r in report["rows"]), 4)
            for r in report["rows"]:
                if r["kind"] == "ZERO":
                    self.assertIsNone(r["crossing"])
                    self.assertIsNone(r["lower_gap_micro"])
                elif r["signal"] == "2021-01-29":
                    self.assertEqual(r["crossing"], "NONE")
                else:
                    self.assertEqual(r["crossing"], "DOWN")
                    self.assertEqual(r["lower_gap_micro"], "0")
                    self.assertEqual(r["target_delta"], -1)
                    self.assertEqual(r["first_boundary_micro"], 10_000*USD)

    def test_upper_touch_and_multiple_lots(self):
        for loss in (1, 300*USD):
            x, y = small([self.v-loss]), small([self.v])
            report = impact.analyze(x, y)
            self.assertEqual(report["totals"]["changed_targets"], 4)
            self.assertEqual(report["totals"]["lag_signals"], 0)
            caps = [r for r in report["rows"] if r["kind"] == "CAP"]
            self.assertTrue(all(r["crossing"] == "UP" for r in caps))
            self.assertEqual(caps[0]["target_delta"], 1 if loss == 1 else 3)
            self.assertEqual(caps[0]["first_boundary_micro"],
                             (caps[0]["base_target"]+1)*10*USD)

    def test_unmatched_and_same_nav(self):
        x = small([self.v])
        y = small([self.v], exit_first=True)
        for left, right, presence, key in [(x, y, "CHANGED_ONLY", "base_target"),
                                           (y, x, "BASE_ONLY", "changed_target")]:
            r = impact.analyze(left, right)
            t = r["totals"]
            self.assertEqual(t["unmatched_keys"], 1)
            self.assertEqual(t["changed_targets"], 4)
            self.assertIsNone(t["first_nav_signal"])
            extra, = [v for v in r["rows"] if v["kind"] == presence]
            self.assertIsNone(extra[key])
            self.assertIsNone(extra["target_delta"])
            cap = next(v for v in r["rows"] if v["kind"] == "CAP")
            self.assertEqual(cap["nav_effect_micro"], "0")
            self.assertEqual(cap["goal_delta_micro"], cap["capital_effect_micro"])
        partial = impact.analyze(x, small([self.v+3_000], exit_first=True))
        self.assertEqual(partial["totals"]["changed_targets"], 0)
        self.assertEqual(partial["totals"]["nav_changed_same_targets"], 0)

    def test_isolation(self):
        x = small([self.v])
        for update in ({"model":"M"}, {"year":"2020"}, {"model":"H"}, {"through":"2021-01-31"},
                       {"synthetic":1}, {"synthetic":False}, {"synthetic":None}):
            self.reject(x, dict(x, **update), "STOP")
        for group in ("lots", "claims", "orders", "daily"):
            y = copy.deepcopy(x)
            y[group].append({"security_id":"INVALID"})
            self.reject(x, y, "STOP")

    def test_absence_vs_contradiction(self):
        x = small([self.v])
        self.reject(x, dict(x, lots=x["lots"][:-1]), "UNKNOWN")
        self.reject(x, dict(x, lots=x["lots"]+[x["lots"][0]]), "STOP")
        for k, v, status in [("capital", None, "UNKNOWN"), ("capital", 1.0, "STOP"),
                             ("capital", "1/0", "STOP"), ("target", True, "STOP"),
                             ("target", 999, "STOP"), ("held", 1, "STOP"),
                             ("mark_cents", 0, "STOP"), ("nav_micro", 3, "STOP"),
                             ("date", "2021-01-31", "STOP")]:
            y = copy.deepcopy(x)
            y["lots"][1][k] = v
            self.reject(x, y, status)

    def test_signal_without_comparable_date(self):
        x = small([self.v])
        y = dict(x, lots=[], daily=[dict(date=x["through"], signal=None)])
        self.reject(x, y, "UNKNOWN")
        result = impact.analyze(y, copy.deepcopy(y))
        self.assertEqual(result["totals"]["confirmed_signals"], 0)
        self.assertIsNone(result["totals"]["first_target_signal"])


class StaticChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, errors = run.collect(ROOT)
        if errors:
            raise AssertionError(errors)

    def test_all_accepted_lots_and_fee(self):
        for name in ("2019_H", "2019_B", "2021_H", "2021_B"):
            data = control(name)
            _, states = confirmed(data, check_envelope(data))
            for s, obs in states.items():
                rows = [r for r in data["lots"] if r["signal"] == s]
                caps = [r for r in rows if r["target"] > 0]
                self.assertEqual({r["security_id"] for r in caps}, obs.top)
                # Независимая сверка оборота с денежными целями и комиссией в центах
                old = [r["held"]*r["mark_cents"] for r in rows]
                def budget(t):
                    flow = sum(abs((t if r["target"] else 0)-value) for r, value in zip(rows, old))
                    return 100_000*t+3*flow
                self.assertEqual(budget(obs.goal/CENT), obs.nav)
                for r in caps:
                    m = obs.margins(r["security_id"])
                    q, p = r["target"], r["mark_cents"]
                    self.assertEqual(m["safe_loss_micro"], obs.nav-budget(q*p))
                    self.assertEqual(m["first_loss_micro"], obs.nav-budget(q*p)+1)
                    self.assertEqual(m["first_gain_micro"], budget((q+1)*p)-obs.nav)
                    self.assertEqual(Q(m["goal_up_micro"])+Q(m["goal_down_micro"]), p*CENT)
                zero = next(r for r in rows if r["target"] == 0)
                with self.assertRaises(Issue):
                    obs.margins(zero["security_id"])

    def test_first_signal_constant_fraction(self):
        first = [r for r in self.tables["lots"] if r["signal"].endswith("-12-31")]
        self.assertEqual(len(first), 4)
        for r in first:
            self.assertEqual(Q(r["capital"]), Q(100000,100003))
            self.assertEqual(r["target"], {"H":922, "B":1045}[r["model"]])
            self.assertEqual(Q(r["fixed_a_down_micro"]), r["safe_loss_micro"])
            self.assertEqual(Q(r["fixed_a_up_micro"]), r["first_gain_micro"])

    def test_four_caps_and_tied_crossings(self):
        edges = self.tables["crossings"]
        self.assertEqual(len(edges), 45)
        self.assertEqual(len({(r["year"],r["model"],r["signal"]) for r in edges}), 44)
        same = [r for r in edges if r["model"] == "B" and r["signal"] == "2021-07-30"]
        self.assertEqual({r["security_id"] for r in same}, {"CUSIP.ZZ0000010","CUSIP.ZZ0000012"})
        self.assertEqual({r["first_loss_micro"] for r in same}, {32732495})
        for r in edges:
            self.assertEqual(r["touch_target"], r["target"])
            self.assertEqual(r["cross_target"], r["target"]-1)
            self.assertEqual(r["cross_nav_micro"], r["touch_nav_micro"]-1)
            self.assertEqual(Q(r["cross_goal_micro"]), Q(r["cross_capital"])*r["cross_nav_micro"]/10)
            self.assertEqual(Q(r["nav_effect_micro"])+Q(r["capital_effect_micro"]),
                             Q(r["cross_goal_micro"])-Q(r["goal_micro"]))

    def test_isolated_below_one_dollar(self):
        # Одна пара сохраненного и граничного сигналов, без общих операций
        obs = control("2021_B")
        test, = [r for r in self.tables["crossings"]
                 if r["signal"] == "2021-02-26" and r["model"] == "B"]
        self.assertEqual(test["first_loss_micro"], 837730)
        self.assertEqual((test["target"],test["fixed_a_target"],test["cross_target"]), (1043,1043,1042))
        d, = [r for r in obs["daily"] if r["signal"] == test["signal"]]
        base = dict(obs, daily=[d], through=d["date"], claims=[], orders=[],
                    lots=[r for r in obs["lots"] if r["signal"] == test["signal"]])
        after = copy.deepcopy(base)
        for r in after["lots"]:
            r.update(nav_micro=test["cross_nav_micro"], capital=test["cross_capital"])
            if r["security_id"] == test["security_id"]:
                r["target"] -= 1
                r["desired"] -= 1
        report = impact.analyze(base, after)
        edge, = [r for r in report["rows"] if r["first_for_security"]]
        self.assertEqual(report["totals"]["changed_targets"], 1)
        self.assertEqual(edge["first_boundary_micro"], 9991940000)
        self.assertEqual(edge["nav_effect_micro"], test["nav_effect_micro"])
        self.assertEqual(edge["capital_effect_micro"], test["capital_effect_micro"])

    def test_static_lag_and_counts(self):
        counts = run.report(self.tables, [])["counts"]
        self.assertEqual([counts[k] for k in ("signals","cap_keys","structural_zeros","exits")],
                         [48,180,608,20])
        self.assertEqual(counts["reference_sensitive_signals"], 12)
        self.assertEqual((counts["fixed_over"], counts["fixed_under"]), (158,17))
        for s in self.tables["books"]:
            key = s["year"]+"_"+s["model"]
            self.assertEqual(s["reference_lag"],
                             {"2019_H":1,"2019_B":0,"2021_H":7,"2021_B":1}[key])

    def test_stop_and_unknown_keep_independent_books(self):
        actual = run.checked
        for reason in ("STOP","UNKNOWN"):
            def unavailable(root, name, pin):
                if name.endswith("/2019_B.json"):
                    raise Issue(name, "Проверка изоляции", reason)
                return actual(root, name, pin)
            with patch.object(run, "checked", unavailable):
                tables, errors = run.collect(ROOT)
            self.assertEqual(len(tables["books"]), 3)
            self.assertEqual(run.report(tables, errors)["status"], reason)

    def test_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"result"
            report = run.run(ROOT, out)
            self.assertEqual(report["status"], "OK")
            self.assertTrue(report["synthetic"])
            self.assertEqual((report["changed_path"], report["market_run"]), ("UNKNOWN","STOP"))
            self.assertEqual(report, json.loads((out/"summary.json").read_bytes()))
            with (out/"lots.csv").open(encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 180)
            body = (out/"section.md").read_text(encoding="utf-8")
            self.assertIn("0,837730",body)
            self.assertIn("0,837729",body)
            self.assertIn("12 из 44",body)
