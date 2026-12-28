"""R84 Astra. Точные авторские проверки на синтетических входах"""

from collections import Counter
from copy import deepcopy
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))


class ForbidSearch:
    @staticmethod
    def find_spec(fullname, path=None, target=None):
        if fullname.split(".")[-1] in ("search", "solve"):
            raise AssertionError(fullname)


sys.meta_path.insert(0, ForbidSearch())
import decision as d
import run


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch("subprocess.Popen", side_effect=AssertionError), patch("os.system", side_effect=AssertionError):
            cls.out, cls.records = run.calculate(ROOT)
        cls.info = run.summary(cls.out)

    def test_complete_domain(self):
        self.assertEqual(len(self.records), 64)
        keys = {(y, s, m, interp+"/"+current) for y in ("2019", "2021")
                for s in run.controls(ROOT, y)["signals"] for m in "HB"
                for interp in ("once", "separate") for current in ("exact", "binary64")}
        self.assertEqual(len(keys), 192)
        self.assertEqual(keys, {(r["year"], r["signal"], r["model"], r["mode"]) for r in self.out["signs"]})
        self.assertEqual(len(self.out["targets"]), 812)
        self.assertFalse(any(m.endswith(".search") for m in sys.modules if m.startswith("_astra84_r66")))

    def test_strict_witnesses_and_turnover(self):
        for row in self.out["signs"]:
            self.assertGreater(row["uniform_bp_per_pp"], Q("3.83038"))
            self.assertGreaterEqual(row["min_bp_per_pp"], row["uniform_bp_per_pp"])
            self.assertGreater(row["log_floor_bp_per_pp"], Q("3.74098"))
            self.assertEqual(row["A"]+d.F*row["T"], 1)
            if row["fixture"] == "mixed":
                self.assertGreater(row["buys_at_cap"], 0)
                self.assertGreater(row["sells_at_cap"], 0)
                self.assertGreater(Q(row["e"]), 0)
        outside = [r for r in self.out["targets"] if not r["active"]]
        self.assertEqual(len(outside), 44)
        self.assertEqual({(r["before"], r["rule"], r["shares"]) for r in outside}, {(101, "CELL", 0)})

    def test_initial_solution_and_fee(self):
        for record in self.records:
            if record["variant"] != "opening":
                continue
            ans = record["answer"]
            self.assertEqual(Counter(t["shares"] for t in ans["targets"].values()), {999: 4, 0: 12})
            for p in ans["proof"].values():
                self.assertEqual(Q(p["A"]), Q(25000, 25003))
                self.assertEqual(Q(p["T"]), Q(10000, 25003))
                self.assertEqual(max(map(Q, p["units"].values())), Q(25000000, 25003))
        self.assertEqual(self.info["opening"]["target_value_gap_usd"], 40)

    def test_controls(self):
        self.assertEqual(self.info["boundary_status"], {"OK": 12, "STOP": 20, "UNKNOWN": 12})
        for row in self.out["controls"]:
            self.assertEqual((row["shares"], row["other_shares"]), (999, 1000))
            self.assertEqual((row["hold_shares"], row["hold_rule"]), (6553, "HOLD"))
        for r in self.out["boundaries"]:
            if r["test"] == "other_account_retagged":
                self.assertEqual(r["reason"], "starting positions")
            if r["test"] == "one_margin":
                self.assertEqual(r["reason"], "sign witnesses")


class Decision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = run.controls(ROOT, "2019")
        cls.first, cls.second = sorted(cls.data["signals"])[:2]
        cls.req = run.request(cls.data, "H", cls.second)
        cls.ans = run.validate(cls.req)

    def denied(self, reply, status="STOP"):
        self.assertEqual(reply["status"], status, reply.get("issues"))
        self.assertEqual(set(reply), {"status", "issues"})
        self.assertTrue(reply["issues"][0]["key"] and reply["issues"][0]["reason"])

    def test_independent_checker_and_no_annual_reads(self):
        req, ans = deepcopy(self.req), deepcopy(self.ans)
        read = Path.read_bytes

        def guarded(path):
            if path.name.startswith("control_") or "output" in path.parts:
                raise AssertionError(path.name)
            return read(path)

        with patch.object(Path, "read_bytes", guarded):
            self.assertEqual(d.process(req), self.ans)
            with patch.object(d, "process", side_effect=AssertionError), \
                    patch.object(d, "solve_budget", side_effect=AssertionError), \
                    patch.object(d, "prove", side_effect=AssertionError), \
                    patch.object(d.rules, "targets", side_effect=AssertionError), \
                    patch.object(d.scenarios, "problem", side_effect=AssertionError):
                self.assertEqual(d.verify(req, ans), {"status": "OK"})
        self.assertEqual((req, ans), (self.req, self.ans))

    def test_isolated_schedule_and_calls(self):
        month = self.data["signals"][self.second]
        template = deepcopy(self.data["template"])
        del template["forecasts"]["boosted_market"]
        sliced = d.kit.decision("2019", "H", self.second, month, template, self.req["account"])
        self.assertEqual(sliced, self.req)
        other = run.request(run.controls(ROOT, "2021"), "B", "2020-12-31")
        self.assertEqual(d.process(other)["status"], "OK")
        self.assertEqual(d.process(sliced), self.ans)
        self.denied(d.verify(other, self.ans))

    def test_kelly_gradient_and_cell_by_hand(self):
        # Прямые отношения для среднего логарифма. Для H при двух продажах D = 1
        doc = self.req["forecast"]
        mats = d.scenarios.matrices(("H", self.second), doc)
        cap = (0, 1, 2, 15)
        for key, p in self.ans["proof"].items():
            rows = mats[key.split("/")[0]]["rows"]
            raw = b"".join(struct.pack("<16d", *r) for r in rows)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), p["matrix_sha256"])
            self.assertEqual(p["D"], "1")
            if key.endswith("/exact"):
                self.assertEqual(Q(p["A"]), Q(99993073, 100000000))
                self.assertEqual(Q(p["T"]), Q(2309, 10000))
            a = Q(p["A"])
            gross = [a*(1+sum(Q(row[i]) for i in cap)/10) for row in rows]
            self.assertEqual(min(gross), Q(p["min_gross"]))
            q = sum(1/g for g in gross)/60
            signs = [-1, -1, 1, -1, -1, -1]+[0]*9+[1]
            self.assertEqual(p["z"], signs)
            total = Q(0)
            for i, col in enumerate(zip(*rows)):
                grad = sum(Q(x)/g for x, g in zip(col, gross))/60
                net = grad-Q(3, 10000)*signs[i]/a
                if i in cap:
                    self.assertGreater(net, 0)
                    total += net
                else:
                    self.assertLess(net, 0)
            self.assertEqual(q+total/10, 1/a)

    def test_valid_cash_rights_and_settlement(self):
        req = deepcopy(self.req)
        b = req["account"]
        b["cash_micro"] -= 9_000_000
        b["rights"] = [dict(security_id=req["active"][1], origin=self.second, planned="2019-02-01",
                            amount_micro=4_000_000)]
        b["unsettled"] = [dict(security_id=req["active"][2], origin="2019-01-30", release="2019-02-04",
                               amount_micro=5_000_000)]
        new = run.validate(req)
        self.assertEqual(new["targets"], self.ans["targets"])
        self.assertNotEqual(new["request_sha256"], self.ans["request_sha256"])
        self.denied(d.verify(req, self.ans))
        b["rights"].append(dict(b["rights"][0], amount_micro=0))
        self.denied(d.process(req))

    def test_initial_balance_and_zero_right(self):
        req = run.request(self.data, "H", self.first)
        b = req["account"]
        b["cash_micro"] += 1
        b["nav_micro"] += 1
        self.denied(d.process(req))
        req = deepcopy(self.req)
        req["account"]["rights"] = [dict(security_id=req["active"][0], origin=self.second,
                                          planned="OUTSIDE", amount_micro=0)]
        self.assertEqual(d.process(req)["status"], "OK")
        req["account"]["rights"][0]["origin"] = "2019-02-01"
        self.denied(d.process(req))

    def test_account_rejections(self):
        for field, value in [("model", "B"), ("date", self.first), ("nav_micro", True),
                             ("cash_micro", -1), ("cash_micro", 0), ("failed_exits", ["blocked"])]:
            req = deepcopy(self.req)
            req["account"][field] = value
            self.denied(d.process(req))
        code = self.req["active"][0]
        for field, val in [("stock", 0), ("stock", False), ("stock", 1.0), ("marks_cents", 999)]:
            req = deepcopy(self.req)
            req["account"][field][code] = val
            self.denied(d.process(req))
        req = deepcopy(self.req)
        del req["account"]["marks_cents"][code]
        self.denied(d.process(req), "UNKNOWN")

    def test_snapshot_rejections(self):
        for field, val in [("year", "2021"), ("model", "M"), ("model", "B"), ("synthetic", 1),
                           ("synthetic", False), ("op", "stage"), ("date", self.first), ("targets", {})]:
            self.denied(d.process(dict(self.req, **{field: val})))
        for key in ["forecast", "matrix_sha256", "account"]:
            self.denied(d.process({k: v for k, v in self.req.items() if k != key}), "UNKNOWN")
        req = deepcopy(self.req)
        req["active"].reverse()
        self.denied(d.process(req))
        req = deepcopy(self.req)
        req["forecast"]["ranks"][0][0] = 0.1
        self.denied(d.process(req))

    def test_missing_and_forged_records(self):
        self.denied(d.verify(self.req, None), "UNKNOWN")
        for mode in d.KEYS:
            bad = deepcopy(self.ans)
            del bad["proof"][mode]
            self.denied(d.verify(self.req, bad), "UNKNOWN")
        for field in sorted(d.CLAIMS):
            bad = deepcopy(self.ans)
            record = bad["proof"]["separate/exact"]
            value = record[field]
            if field == "units":
                value[self.req["active"][0]] = "77"
            elif type(value) is list:
                value[0] = 77 if type(value[0]) is int else "77"
            else:
                record[field] = "77"
            with self.subTest(field=field):
                self.denied(d.verify(self.req, bad))

    def test_target_substitutions(self):
        for field, value in [("shares", 1000), ("shares", 999.0), ("rule", "HOLD")]:
            altered = deepcopy(self.ans)
            altered["targets"][self.req["active"][0]][field] = value
            self.denied(d.verify(self.req, altered))
        altered = deepcopy(self.ans)
        altered["targets"][self.req["active"][6]]["shares"] = False
        self.denied(d.verify(self.req, altered))
        altered = deepcopy(self.ans)
        altered["targets"][next(iter(set(altered["targets"])-set(self.req["active"])))]["shares"] = 1
        self.denied(d.verify(self.req, altered))

    def test_exact_kink(self):
        req = run.request(self.data, "H", self.second, "cap_hold")
        ans = run.validate(req)
        for p in ans["proof"].values():
            self.assertEqual((p["z"][0], p["x"][0], p["c"][0]), (0, "6553/65536", "6553/65536"))
            self.assertEqual(Q(p["T"]), Q(20000, 65536))
            self.assertGreater(Q(p["min_kappa"])*d.F, 0)
        ans["targets"][req["active"][0]]["rule"] = "CELL"
        self.denied(d.verify(req, ans))

    def test_split_cells_and_faces(self):
        req = run.request(self.data, "H", self.second, "split_cell")
        e = Q(1, 10)
        units = lambda v: (1-d.F*v)*100012/(1+4*d.F*d.U)
        self.assertEqual(units(e), 99997)
        self.assertLess(units(Q(float(e))), 99997)
        self.assertGreater(units(Q(float(e))), 99996)
        self.denied(d.process(req), "UNKNOWN")
        self.denied(d.process(run.request(self.data, "H", self.second, "split_face")))

    def test_exit_threshold_same_nav(self):
        for quantity in (333, 334):
            req = run.request(self.data, "H", self.second, f"exit_{quantity}")
            self.assertEqual(req["account"]["nav_micro"], 100013000000)
            ans = run.validate(req)
            code = req["active"][0]
            headroom = 1000000-3000*quantity
            for mode, p in ans["proof"].items():
                units = Q(p["units"][code])
                self.assertEqual(units >= 1000, headroom >= 0)
                if mode.endswith("/exact"):
                    self.assertEqual((units-1000)*100012000, headroom)
            self.assertEqual(ans["targets"][code]["shares"], 1000 if quantity == 333 else 999)


if __name__ == "__main__":
    unittest.main(verbosity=2)
