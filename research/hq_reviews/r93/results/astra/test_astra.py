"""Авторские проверки изолированных входов R93, без построения траекторий"""

from copy import deepcopy
from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analysis as a
import decision as d


class Astra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = list(a.cases())
        cls.before = [d.kit.digest(req) for _, req in cls.samples]
        cls.data = a.analyze(cls.samples)
        cls.report = a.summary(*cls.data)
        cls.first = cls.samples[0][1]
        cls.answer = cls.data[0][0]["answer"]
        cls.second = cls.samples[1][1]
        cls.later = cls.data[0][1]["answer"]

    def reject(self, result, status="STOP"):
        self.assertEqual(result["status"], status)
        self.assertNotIn("targets", result)
        self.assertTrue(result["issues"][0]["reason"])
        self.assertTrue(result["issues"][0]["key"])

    def test_isolated_samples(self):
        self.assertEqual(self.report["status"], "OK")
        self.assertEqual(self.report["counts"], {"OK": 8, "UNKNOWN": 0, "STOP": 0})
        self.assertEqual([len(x) for x in self.data], [8, 16, 16, 8, 24])
        self.assertEqual(self.before, [d.kit.digest(req) for _, req in self.samples])
        self.assertEqual(len(set(self.before)), 8)
        for (t, req), record in zip(self.samples, self.data[0], strict=True):
            answer = record["answer"]
            self.assertEqual(answer["request_sha256"], d.kit.digest(req))
            self.assertEqual(set(answer["proof"]), {"separate/exact", "separate/binary64",
                                                    "once/exact", "once/binary64"})
            self.assertEqual(len(req["forecast"]["forecasts"]), 1)
            self.assertEqual(req["account"]["nav_micro"], 100_000_000_000)
            for mode, proof in answer["proof"].items():
                self.assertEqual(proof["request_sha256"], answer["request_sha256"])
                self.assertEqual(proof["matrix_sha256"], req["matrix_sha256"][mode.split("/")[0]])
                self.assertEqual("capital" in proof, t == 1)
                self.assertEqual("A" in proof, t == 2)

    def test_direct_lots_all_openings(self):
        for row in self.data[1]:
            if row["model"] == "H":
                i, price, lot = 16, 10_840_000, 922
            else:
                i, price, lot = 4, 9_560_000, 1045
            self.assertEqual(row["security_id"], f"CUSIP.ZZ{i:07d}")
            self.assertEqual(row["price_cents"]*10_000, price)
            self.assertEqual(row["shares"], lot)
            self.assertEqual(row["rule"], "CELL")
            value = Q(10**15, 100_003)
            self.assertEqual(Q(row["target_micro"]), value)
            self.assertEqual(Q(row["fee_micro"]), value*3/10_000)
            self.assertEqual(10*value + Q(row["fee_micro"]), 100_000_000_000)
            self.assertEqual(Q(row["capital"]), 10*Q(row["x"]))
            self.assertEqual(Q(row["down_micro"]), value - lot*price)
            self.assertEqual(Q(row["up_micro"]), (lot+1)*price - value)
            self.assertEqual(Q(row["down"])*price, Q(row["down_micro"]))
            self.assertEqual(Q(row["up"])*price, Q(row["up_micro"]))
            self.assertTrue(0 < Q(row["down"]) < 1)
            if i == 4:
                self.assertLess(Q(row["up_micro"]), 60_000)
                self.assertEqual(round(Q(row["units"])), lot+1)

    def test_full_matrices_and_strict_optimum(self):
        columns = {}
        for (t, req), result in zip(self.samples, self.data[0], strict=True):
            if t != 1:
                continue
            j = 15 if req["model"] == "H" else 3
            matrices = d.core.scenarios.matrices((req["model"], req["signal"]), req["forecast"])
            for interp, matrix in matrices.items():
                rows = matrix["rows"]
                r = [Q(row[j]) for row in rows]
                rest = [Q(v) for row in rows for i, v in enumerate(row) if i != j]
                self.assertEqual((len(r), len(rest)), (60, 900))
                self.assertLess(max(rest), 0)
                self.assertEqual(sorted(r), columns.setdefault(interp, sorted(r)))
                f = Q(3, 10_000)
                # Одна строка и среднее дают разные знаки
                terms = [(v-f)*(10+f)/(10+v) for v in r]
                self.assertEqual(sum(v < 0 for v in terms), 30)
                self.assertGreater(sum(terms), 0)
                self.assertGreater(sum(v-f for v in r), sum(terms))
                for current in ("exact", "binary64"):
                    proof = result["answer"]["proof"][interp+"/"+current]
                    self.assertEqual(Q(proof["other_max"]), max(rest))
                    self.assertEqual(Q(proof["min_gross"]), (10+min(r))/(10+f))
                    self.assertGreater(Q(proof["min_gross"]), Q(1, 10**9))
                    self.assertEqual(Q(proof["derivative"]), sum(terms)/60)
                    self.assertEqual((proof["negative"], proof["adverse"]), (30, 30))
                    self.assertEqual(proof["min_row"], r.index(min(r))+1)

    def test_exact_fee_thresholds(self):
        for row in self.data[3]:
            req = next(req for _, req in self.samples if a.key(req) == a.key(row))
            matrix = d.core.scenarios.matrices((req["model"], req["signal"]),
                                               req["forecast"])[row["interp"]]
            j = req["active"].index(row["security_id"])
            r = [Q(line[j]) for line in matrix["rows"]]
            cap = Q(row["cap_bp"])/10_000
            zero = Q(row["zero_bp"])/10_000
            # Независимо проверяем равенства при обеих границах без перебора тарифов
            self.assertEqual(sum((v-cap)/(10+v) for v in r), 0)
            self.assertEqual(sum(v-zero for v in r), 0)
            self.assertEqual(Q(row["gap_bp"]), 10_000*(zero-cap))
            self.assertTrue(Q("6.825674") < cap*10_000 < Q("6.825675"))
            self.assertTrue(11 < zero*10_000 < Q("11.000000000001"))
            self.assertTrue(3 < cap*10_000 < 10 < zero*10_000)
            self.assertGreater(Q(row["floor_until_zero"]), d.FLOOR)
        caps = {r["interp"]: Q(r["cap_bp"]) for r in self.data[3]}
        self.assertTrue(0 < caps["separate"]-caps["once"] < Q(1, 10**14))

    def test_traps_and_missing_certificate(self):
        self.assertEqual(self.report["challenges"], dict(OK=0, STOP=20, UNKNOWN=4))
        self.assertEqual(self.report["unexpected"], [])
        self.reject(d.verify(self.first, None), "UNKNOWN")
        for mode in d.MODES:
            a1 = deepcopy(self.answer)
            del a1["proof"][mode]
            self.reject(d.verify(self.first, a1), "UNKNOWN")
            a2 = deepcopy(self.answer)
            del a2["proof"][mode]["capital"]
            self.reject(d.verify(self.first, a2), "UNKNOWN")

    def test_proof_fields_each_mode(self):
        for mode in d.MODES:
            for field, value in self.answer["proof"][mode].items():
                with self.subTest(mode=mode, field=field):
                    fake = deepcopy(self.answer)
                    fake["proof"][mode][field] = value+1 if type(value) is int else "0"
                    self.reject(d.verify(self.first, fake))

    def test_wrong_target_or_extra_position(self):
        for sid, target in self.answer["targets"].items():
            fake = deepcopy(self.answer)
            fake["targets"][sid]["shares"] += 1
            self.reject(d.verify(self.first, fake))
            if target["shares"] == 0:
                fake["targets"][sid]["shares"] = False
                self.reject(d.verify(self.first, fake))
        fake = deepcopy(self.answer)
        fake["targets"][self.first["active"][-1]]["rule"] = "HOLD"
        self.reject(d.verify(self.first, fake))
        self.assertEqual(d.verify(self.first, json.loads(json.dumps(self.answer))), {"status": "OK"})

    def test_other_date_or_book_including_forged_hash(self):
        for i in (1, 2, 4):
            req = self.samples[i][1]
            self.reject(d.verify(req, self.answer))
            fake = deepcopy(self.answer)
            fake["request_sha256"] = d.kit.digest(req)
            self.reject(d.verify(req, fake))
        self.reject(d.verify(self.first, self.later))

    def test_nonempty_or_wrong_initial(self):
        for issue in ("holding", "cash", "rights", "unsettled", "model"):
            req = deepcopy(self.first)
            b = req["account"]
            if issue == "holding":
                sid = req["active"][1]
                b["stock"][sid] = 1
                b["marks_cents"][sid] = req["marks_cents"][sid]
                b["cash_micro"] -= req["marks_cents"][sid]*10_000
            elif issue == "cash":
                b["cash_micro"] = b["nav_micro"] = 99_999_999_999
            elif issue == "model":
                b["model"] = "B"
            else:
                b[issue] = [dict(security_id=req["active"][1], origin=req["signal"],
                                 amount_micro=10_000, planned="OUTSIDE", release="OUTSIDE")]
            self.reject(d.process(req))

    def test_tampered_snapshot_in_both_branches(self):
        for req, ans in ((self.first, self.answer), (self.second, self.later)):
            for change in ("date", "order", "forecast", "matrix", "mark", "future", "model"):
                fake = deepcopy(req)
                if change == "date":
                    fake["signal"] = fake["date"] = fake["next_session"]
                elif change == "order":
                    fake["active"].reverse()
                    fake["forecast"]["ids"] = fake["active"].copy()
                elif change == "forecast":
                    fake["forecast"]["forecasts"]["history"][0][1] += 0.0001
                elif change == "matrix":
                    fake["matrix_sha256"]["once"] = "0"*64
                elif change == "mark":
                    fake["marks_cents"][fake["active"][0]] += 1
                elif change == "model":
                    fake["model"] = "M"
                else:
                    fake["future"] = {}
                with self.subTest(change=change, signal=req["signal"]):
                    self.reject(d.process(fake))
                    self.reject(d.verify(fake, ans))

    def test_missing_observation(self):
        for req in (self.first, self.second):
            source = deepcopy(req)
            del source["marks_cents"][req["active"][0]]
            self.reject(d.process(source), "UNKNOWN")
            source = deepcopy(req)
            del source["account"]["cash_micro"]
            self.reject(d.process(source), "UNKNOWN")

    def test_second_probes(self):
        for (t, req), result in zip(self.samples, self.data[0], strict=True):
            if t != 2:
                continue
            stock = req["account"]["stock"]
            self.assertEqual(len(stock), 16)
            self.assertTrue(all(v == 40 + 7*int(k[-7:]) for k, v in stock.items()))
            targets = result["answer"]["targets"]
            self.assertEqual(targets["CUSIP.ZZ0000001"], {"shares": 0, "rule": "CELL"})
            self.assertEqual(len([v for v in targets.values() if v["shares"] > 0]), 4)
            self.assertEqual(len(targets), 17)
            for record in result["answer"]["proof"].values():
                self.assertEqual(Q(record["A"]) + d.F*Q(record["T"]), 1)
                self.assertGreaterEqual(Q(record["min_gross"]), d.FLOOR)

    def test_empty_second_account_keeps_late_branch(self):
        req = deepcopy(self.second)
        req["account"].update(stock={}, marks_cents={}, cash_micro=100_000_000_000)
        result = d.process(req)
        self.assertEqual(d.verify(req, result), {"status": "OK"})
        self.assertTrue(all("A" in p for p in result["proof"].values()))
        self.assertEqual(sum(v["shares"] > 0 for v in result["targets"].values()), 4)
        self.reject(d.verify(req, self.later))

    def test_incomplete_sample_does_not_destroy_others(self):
        bad = deepcopy(self.first)
        del bad["account"]["stock"]
        other = deepcopy(self.first)
        other["account"]["cash_micro"] -= 1
        data = a.analyze([(1, bad), (1, other), (2, self.second)])
        report = a.summary(*data)
        self.assertEqual(report["status"], "STOP")
        self.assertEqual(report["counts"], dict(OK=1, STOP=1, UNKNOWN=1))
        self.assertEqual(report["second_proofs"], 4)
        self.assertEqual(data[0][0]["account"], bad["account"])
