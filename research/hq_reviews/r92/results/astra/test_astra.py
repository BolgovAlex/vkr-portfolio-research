"""Проверки независимых входов, границ и отказов на учебных данных"""

from copy import deepcopy
from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analysis as a
import decision as d
import examples


class Astra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = list(a.cases())
        cls.before = [d.kit.digest(req) for req in cls.requests]
        cls.evidence, cls.rows, cls.signals = a.evaluate(cls.requests)
        cls.report = a.summary(cls.evidence, cls.rows, cls.signals)
        cls.req = cls.requests[1]
        cls.ans = cls.evidence[1]["answer"]

    def refusal(self, out, status="STOP"):
        self.assertEqual(out["status"], status)
        self.assertTrue(out["issues"][0]["key"])
        self.assertTrue(out["issues"][0]["reason"])
        self.assertNotIn("targets", out)

    def test_schedules_and_probe_reset(self):
        self.assertEqual(len(set(self.before)), 48)
        self.assertEqual(self.before, [d.kit.digest(r) for r in self.requests])
        for year in ("2019", "2021"):
            for model in ("H", "B"):
                group = [r for r in self.requests if (r["year"], r["model"]) == (year, model)]
                self.assertEqual(len(group), 12)
                previous = []
                for r in group:
                    b = r["account"]
                    self.assertEqual(b["nav_micro"], 100_000_000_000)
                    self.assertEqual(b["stock"], {c: 40 + 7*int(c[-7:]) for c in previous})
                    self.assertEqual(b["marks_cents"], {c: r["marks_cents"][c] for c in previous})
                    self.assertFalse(b["unsettled"] or b["rights"])
                    previous = r["active"]

    def test_verification_and_four_modes(self):
        self.assertEqual(self.report["counts"], {"OK": 48, "UNKNOWN": 0, "STOP": 0})
        self.assertEqual(len(self.rows), 812*4)
        self.assertEqual(len(self.signals), 48*4)
        self.assertTrue(self.report["all_modes_agree"])
        for stamp, item, req in zip(self.before, self.evidence, self.requests, strict=True):
            answer = item["answer"]
            self.assertEqual(answer["request_sha256"], stamp)
            self.assertEqual(set(answer["targets"]), set(req["active"]) | set(req["account"]["stock"]))
            self.assertEqual(set(answer["proof"]), {"separate/exact", "separate/binary64",
                                                    "once/exact", "once/binary64"})
            for mode, proof in answer["proof"].items():
                self.assertEqual(proof["request_sha256"], stamp)
                self.assertEqual(proof["matrix_sha256"], req["matrix_sha256"][mode.split("/")[0]])
                self.assertTrue(all(Q(v) > 0 for v in proof["margins"]))
                self.assertGreater(Q(proof["min_gross"]), 0)
                self.assertTrue(all(1 <= i <= 60 for i in proof["first_rows"]))

    def test_direct_formula_for_all_probes(self):
        # Только для данных probe все потолки покупаются, остальные остатки выходят
        for req, result in zip(self.requests, self.evidence, strict=True):
            ids, b = req["active"], req["account"]
            caps = {ids[j-1] for j in ((1, 2, 3, 16) if req["model"] == "H" else (2, 3, 4, 5))}
            for mode, proof in result["answer"]["proof"].items():
                net = Q()
                for sid, held in b["stock"].items():
                    share = Q(held*b["marks_cents"][sid]*10_000, b["nav_micro"])
                    if mode.endswith("binary64"):
                        share = Q(float(share))
                    net += -share if sid in caps else share
                capital = (1 - 3*net/10_000) / (1 + Q(12, 100_000))
                self.assertEqual(Q(proof["A"]), capital)
                self.assertEqual(Q(proof["T"]), net + 4*capital/10)
                for sid, target in result["answer"]["targets"].items():
                    money = capital * b["nav_micro"]/10 if sid in caps else Q()
                    count = money / (req["marks_cents"][sid]*10_000)
                    self.assertEqual(count, Q(proof["units"][sid]))
                    self.assertEqual(target, dict(rule="CELL", shares=int(count)))
                    if sid in caps:
                        self.assertGreater(count, b["stock"].get(sid, 0))

    def test_distances_and_money(self):
        for r in self.rows:
            v = Q(r["units"])
            self.assertEqual(Q(r["down"]), v - r["shares"])
            self.assertEqual(Q(r["up"]), r["shares"] + 1 - v)
            self.assertTrue(0 <= Q(r["down"]) < 1)
            self.assertEqual(Q(r["nearest"]), abs(v-round(v)))
            if v == 0:
                self.assertIsNone(r["delta_micro"])
                self.assertIsNone(r["shares_10"])
                self.assertNotIn(r["action"], ("HOLD", "BUY"))
                continue
            x = Q(r["target_micro"])
            price = r["price_cents"] * 10_000
            self.assertEqual(v * price, x)
            self.assertEqual(r["shares_10"], 999)
            self.assertTrue(999 * 10_000_000 <= x < 1000 * 10_000_000)
            self.assertEqual(r["delta_micro"], price * (999 - r["shares"]))
            self.assertGreater(r["delta_micro"] * (price - 10_000_000), 0)

    def test_extremes_and_denominators(self):
        totals = self.report["reference_totals"]
        self.assertEqual([totals[k] for k in ("positive", "changed", "fewer", "more")], [192, 192, 102, 90])
        self.assertEqual([totals[k] for k in ("buy", "sell", "hold", "zero", "exit")], [192, 506, 0, 70, 44])
        self.assertEqual((totals["abs_micro"], totals["signed_micro"]), (71_248_580_000, 420_940_000))
        peak = self.report["largest_usd"]
        self.assertEqual((peak["signal"], peak["security_id"], peak["shares"], peak["delta_micro"]),
                         ("2019-01-31", "CUSIP.ZZ0000017", 901, 98*11_090_000))
        near = self.report["nearest"]
        self.assertEqual((near["model"], near["signal"], near["shares"], near["down"]),
                         ("B", "2019-08-30", 988, "66657/25303036"))
        self.assertEqual(self.report["nearest_any_mode"]["security_id"], near["security_id"])
        self.assertEqual(self.report["minimum"]["delta_shares"], -92)
        self.assertEqual(self.report["largest_signal"]["abs_micro"], 2_950_410_000)
        start = 0
        for s in self.signals:
            block = self.rows[start:start+s["codes"]]
            start += s["codes"]
            self.assertEqual(s["abs_micro"], sum(abs(r["delta_micro"]) for r in block if r["units"] != "0"))
            self.assertEqual(s["signed_micro"], sum(r["delta_micro"] for r in block if r["units"] != "0"))
            self.assertEqual(Q(s["capital_micro"]) + Q(s["fee_micro"]), s["nav_micro"])

    def test_exact_and_ambiguous_integer(self):
        cases = dict(examples.boundaries(self.req))
        exact = cases["CELL_EXACT"]
        first = exact["active"][0]
        answer = d.process(exact)
        self.assertEqual(d.verify(exact, answer), {"status": "OK"})
        self.assertEqual(answer["targets"][first], {"shares": 1000, "rule": "CELL"})
        self.assertEqual({p["units"][first] for p in answer["proof"].values()}, {"1000"})
        split = cases["CELL_SPLIT"]
        nav = split["account"]["nav_micro"]
        self.assertEqual(nav, 92_911_150_943)
        self.assertEqual(nav - exact["account"]["nav_micro"], 2943)
        f = Q(3, 10_000)
        c = Q(9_810_000, nav)
        self.assertGreater(Q(float(c)), c)
        units = [(1-f*w)*nav / ((10+4*f)*9_290_000) for w in (c, Q(float(c)))]
        self.assertEqual(units[0], 1000)
        self.assertTrue(999 < units[1] < 1000)
        result = d.process(split)
        self.refusal(result, "UNKNOWN")
        self.assertIn(first, result["issues"][0]["key"])

    def test_sale_and_strict_hold(self):
        cases = dict(examples.boundaries(self.req))
        first = self.req["active"][0]
        for req, sign, rule in ((cases["CAP_SELL"], -1, "CELL"), (cases["STRICT_HOLD"], 0, "HOLD")):
            answer = d.process(req)
            self.assertEqual(d.verify(req, answer), {"status": "OK"})
            self.assertEqual({p["z"][0] for p in answer["proof"].values()}, {sign})
            target = answer["targets"][first]
            self.assertEqual(target["rule"], rule)
            self.assertEqual(next(a.row_data(req, answer, a.REF))["action"], "HOLD" if not sign else "SELL")
            if rule == "HOLD":
                self.assertEqual(target["shares"], req["account"]["stock"][first])
                self.assertEqual(Q(answer["proof"][a.REF]["A"]), Q(32765, 32768))
                target["rule"] = "CELL"
                self.refusal(d.verify(req, answer))

    def test_binding_of_prices_codes_forecast_and_hashes(self):
        for kind in ("swap", "rename", "stale", "matrix", "forecast", "future", "model"):
            req = deepcopy(self.req)
            active, marks = req["active"], req["marks_cents"]
            i, j = active[:2]
            if kind == "swap":
                marks[i], marks[j] = marks[j], marks[i]
            elif kind == "rename":
                active[0] = "CUSIP.ZZ0000099"
                marks[active[0]] = marks.pop(i)
                req["forecast"]["ids"] = active.copy()
            elif kind == "stale":
                req["marks_cents"] = dict.fromkeys(marks, 1000)
            elif kind == "matrix":
                req["matrix_sha256"]["once"] = "0"*64
            elif kind == "forecast":
                req["forecast"]["forecasts"]["history"][0][1] = 0.051
            elif kind == "future":
                req["prices_cents"] = marks
            else:
                req["model"] = "M"
            with self.subTest(kind=kind):
                self.refusal(d.process(req))
                self.refusal(d.verify(req, self.ans))

    def test_account_with_right_and_sale_same_nav(self):
        req = deepcopy(self.req)
        b = req["account"]
        common = dict(security_id=req["active"][0], origin="2019-01-30")
        b["rights"] = [dict(common, planned="2019-02-05", amount_micro=400_000)]
        b["unsettled"] = [dict(common, release="2019-02-01", amount_micro=930_000)]
        b["cash_micro"] -= 1_330_000
        current = d.process(req)
        self.assertEqual(d.verify(req, current), {"status": "OK"})
        self.assertEqual(current["targets"], self.ans["targets"])
        self.assertNotEqual(current["request_sha256"], self.ans["request_sha256"])
        self.refusal(d.verify(req, self.ans))
        b["unsettled"][0]["release"] = req["signal"]
        self.refusal(d.process(req))

    def test_bad_account_or_initial(self):
        req = deepcopy(self.requests[0])
        b = req["account"]
        b["cash_micro"] = b["nav_micro"] = 99_999_999_999
        self.refusal(d.process(req))
        for field, value in (("nav_micro", 9), ("cash_micro", False), ("model", "B"),
                             ("date", "2019-01-30"), ("unsettled", {})):
            req = deepcopy(self.req)
            req["account"][field] = value
            self.refusal(d.process(req))
        req = deepcopy(self.req)
        sid = req["active"][0]
        req["account"]["stock"][sid] = True
        self.refusal(d.process(req))

    def test_missing_fields_and_exit(self):
        exit_code, = set(self.req["account"]["stock"]) - set(self.req["active"])
        self.assertEqual(self.ans["targets"][exit_code], {"shares": 0, "rule": "CELL"})
        for sid in (exit_code, self.req["active"][0]):
            req = deepcopy(self.req)
            del req["marks_cents"][sid]
            self.refusal(d.process(req), "UNKNOWN")
            self.refusal(d.verify(req, self.ans), "UNKNOWN")
        missing = deepcopy(self.ans)
        del missing["targets"][exit_code]
        self.refusal(d.verify(self.req, missing), "UNKNOWN")
        self.refusal(d.verify(self.req, None), "UNKNOWN")

    def test_target_change_and_foreign_answers(self):
        for i in (0, 13, 25):
            self.refusal(d.verify(self.requests[i], self.ans))
        for sid in (self.req["active"][0], "CUSIP.ZZ0000001"):
            alt = deepcopy(self.ans)
            alt["targets"][sid]["shares"] += 1
            self.refusal(d.verify(self.req, alt))
        self.assertEqual(d.verify(self.req, json.loads(json.dumps(self.ans))), {"status": "OK"})

    def test_spoof_each_mode(self):
        for mode in a.MODES:
            missing = deepcopy(self.ans)
            del missing["proof"][mode]
            self.refusal(d.verify(self.req, missing), "UNKNOWN")
            for field in ("A", "D", "min_gross", "margins", "first_rows", "x", "z", "units"):
                answer = deepcopy(self.ans)
                proof = answer["proof"][mode]
                if field == "units":
                    proof[field][self.req["active"][0]] = "1"
                elif isinstance(proof[field], list):
                    proof[field][0] = 0 if field in ("z", "first_rows") else "0"
                else:
                    proof[field] = "0"
                with self.subTest(mode=mode, field=field):
                    self.refusal(d.verify(self.req, answer))

    def test_isolated_controls(self):
        statuses = {t["case"]: t["status"] for t in examples.checks(self.req, self.ans)}
        self.assertEqual(statuses, dict(CELL_EXACT="OK", CELL_SPLIT="UNKNOWN", CAP_SELL="OK",
                                       STRICT_HOLD="OK", SWAP_ID_PRICE="STOP", OLD_MARK="STOP",
                                       ACCOUNT_TRANSFER="STOP", BAD_PROOF="STOP", MISSING_MODE="UNKNOWN"))

    def test_partial_results(self):
        bad = deepcopy(self.req)
        del bad["account"]["cash_micro"]
        other = deepcopy(self.req)
        other["account"]["date"] = self.req["next_session"]
        data = a.evaluate([self.requests[0], bad, other])
        report = a.summary(*data)
        self.assertEqual(report["status"], "STOP")
        self.assertEqual(report["counts"], dict(OK=1, UNKNOWN=1, STOP=1))
        self.assertEqual(report["confirmed_modes"], 4)
        self.assertEqual(report["reference_totals"]["positive"], 4)
        self.assertEqual(data[0][1]["account"], bad["account"])
