"""Проверки срезов, вымышленных зависимостей и среднего логарифма"""

from collections import Counter
from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))


class ForbidSearch:
    @staticmethod
    def find_spec(fullname, path=None, target=None):
        if fullname.split(".")[-1] in {"search", "solve"}:
            raise AssertionError(fullname)


sys.meta_path.insert(0, ForbidSearch())
import run
import feed
import adapter
import counterexample as example
import practice


def sha(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Dated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.verify_inputs(ROOT)
        with patch.object(adapter, "process", side_effect=AssertionError):
            cls.slices, cls.audit, cls.errors = run.static(ROOT)
        y = "2021"
        w = next(w for w in run.windows(ROOT, y) if w["replaced"] == "1")
        cls.q = run.query_at(run.documents(ROOT, y), w, "H")

    def denied(self, q):
        r = feed.select(q)
        self.assertEqual(set(r), {"issues", "status"})
        self.assertEqual(r["status"], "STOP")
        self.assertTrue(r["issues"][0]["key"] and r["issues"][0]["reason"])

    def test_hashes_and_complete_keys(self):
        actual = {(r["year"], r["signal"], r["date"], r["stream"]):
                  (r["active_sha256"], r["payload_sha256"]) for r in self.slices}
        self.assertEqual(len(actual), 48)
        for year in ("2019", "2021"):
            docs = run.documents(ROOT, year)
            for day, by_method in docs.items():
                for model, method in [("H", "history"), ("B", "boosted_market")]:
                    item = by_method[method]
                    self.assertEqual(actual[year, day, day, model], (sha(item["forecast"]["ids"]), sha(item)))
                    mats = feed._forecast((model, day), item["forecast"], item["matrix_sha256"])
                    for mode in ("separate", "once"):
                        h = hashlib.sha256()
                        for row in mats[mode]["rows"]:
                            h.update(struct.pack("<16d", *row))
                        self.assertEqual(h.hexdigest(), item["matrix_sha256"][mode])

    def test_stateless_and_no_disk(self):
        original = deepcopy(self.q)
        with patch("io.open", side_effect=AssertionError), patch("builtins.open", side_effect=AssertionError):
            got = feed.select(self.q)
            self.assertEqual(set(got), {"status", "year", "date", "signal", "active", "payload"})
            self.assertEqual(got["signal"], "2021-08-31")
            got["active"].reverse()
            got["payload"]["forecast"]["ids"].pop()
            self.assertEqual(self.q, original)
            self.assertEqual(feed.select(self.q)["payload"], original["snapshot"])

    def test_cuts_and_negative_pairs(self):
        self.assertTrue(all(r["prefix"] and r["single"] for r in self.audit))
        self.assertEqual(Counter(r["removed_later"] for r in self.audit), {n: 4 for n in range(12)})
        self.assertEqual(Counter(r["test"] for r in self.errors),
                         {k: 48 for k in ("other_year", "date", "slot", "model", "column_order",
                                          "both_labels_swapped", "separate", "once")})
        self.assertEqual({r["signal"] for r in self.audit if r["replaced"] == "1"}, {"2021-08-31"})

    def test_interleaved_calls_at_year_boundary(self):
        baseline = feed.select(self.q)
        for year in reversed(run.YEARS):
            docs = run.documents(ROOT, year)
            for w in reversed(run.windows(ROOT, year)):
                other = run.query_at(docs, w, "B")
                self.assertEqual(feed.select(other)["payload"], docs[w["signal"]]["boosted_market"])
                self.assertEqual(feed.select(self.q), baseline)

    def test_numeric_identity_not_column_identity(self):
        bad = dict(run.invalid_keys(self.q))["both_labels_swapped"]
        item = bad["snapshot"]
        self.assertEqual(item["matrix_sha256"], self.q["snapshot"]["matrix_sha256"])
        self.assertEqual(bad["active"], item["forecast"]["ids"])
        self.assertNotEqual(bad["active"], self.q["active"])
        feed._forecast(("H", bad["signal"]), item["forecast"], item["matrix_sha256"])
        self.assertEqual(feed.select(bad)["issues"][0]["reason"], "unbound window or document")

    def test_schema_date_and_training(self):
        for key in self.q:
            self.denied({k: v for k, v in self.q.items() if k != key})
        self.denied(dict(self.q, schedule=dict(self.q["schedule"], replaced="0")))
        self.denied(dict(self.q, rows=[]))
        self.denied(dict(self.q, model=True))
        self.denied(dict(self.q, active=self.q["active"][:15]))
        self.denied(dict(self.q, snapshot=dict(self.q["snapshot"], another={})))
        for field in ("last_train_exit", "signal"):
            q = deepcopy(self.q)
            q["snapshot"]["forecast"][field] = q["schedule"]["next_session"]
            self.denied(q)
        q = deepcopy(self.q)
        doc = q["snapshot"]["forecast"]
        doc["forecasts"]["boosted_market"] = doc["forecasts"]["history"]
        self.denied(q)
        for x in (True, float("nan"), float("inf"), None):
            q = deepcopy(self.q)
            q["snapshot"]["forecast"]["ranks"][0][0] = x
            self.denied(q)


class Practice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(feed, "select", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError), patch("os.system", side_effect=AssertionError):
            cls.rows, cls.plans, cls.effects = practice.exercise(run.training_data(ROOT, y) for y in run.YEARS)
        cls.kernel = adapter._r82.program().kernel
        cls.data = run.training_data(ROOT, "2019")
        cls.req = practice.fixture(cls.data, "H", 1, cls.kernel)

    def test_outcomes_and_last_confirmed(self):
        self.assertEqual(len(self.rows), 96)
        self.assertEqual(Counter(r["status"] for r in self.rows), {"OK": 44, "STOP": 40, "UNKNOWN": 12})
        for r in self.rows:
            self.assertEqual(r["last_confirmed"], "" if r["condition"] == "state_absent" else r["signal"])
            self.assertEqual(bool(r["reason"]), r["status"] != "OK")
            if r["op"] == "verify":
                self.assertEqual(r["status"], "STOP")
        self.assertEqual(Counter(r["reason"] for r in self.rows if r["op"] == "verify"),
                         {"plan digest": 8, "NO_EXECUTION": 4, "missing file": 4})

    def test_required_mark_at_constant_nav(self):
        for y in run.YEARS:
            for m in "HB":
                sub = [r for r in self.rows if (r["year"], r["model"]) == (y, m)]
                outside = {r["condition"]: r["status"] for r in sub if r["case"] == "outside_mark"}
                self.assertEqual(outside, dict(no_position_no_mark="OK", one_share_with_mark="OK",
                                              one_share_no_mark="STOP",
                                              position_and_mark_deleted_same_balance="STOP"))
                plans = {p["variant"]: p for p in self.plans if (p["year"], p["model"]) == (y, m)}
                held, zero, free = [plans[k] for k in ("held", "zero", "available")]
                self.assertEqual(len({p["nav_usd"] for p in (held, zero, free)}), 1)
                self.assertEqual((held["holdings"], zero["holdings"]), (17, 16))
                self.assertEqual(D(zero["settled_usd"])-D(held["settled_usd"]), 10)
                self.assertEqual(D(free["settled_usd"])-D(held["settled_usd"]), 4)
                self.assertEqual(len({p["plan_sha256"] for p in plans.values()}), 4)

    def test_same_matrices_other_dates(self):
        for m in "HB":
            plans = [p for p in self.plans if p["model"] == m]
            self.assertEqual(len({(p["once"], p["separate"]) for p in plans}), 1)
            self.assertEqual(len({p["request_sha256"] for p in plans}), 8)
            self.assertEqual(len({p["first"] for p in plans}), 2)

    def test_missing_one_book_and_control(self):
        for y in run.YEARS:
            for model in "HB":
                events = [r for r in self.rows if r["year"] == y and r["case"] == "independent"
                          and r["affected"] == model]
                self.assertEqual([r["status"] for r in events], ["UNKNOWN", "OK"])
                self.assertEqual({r["model"] for r in events}, set("HB"))

    def test_bad_inputs_leave_no_stage(self):
        bad = deepcopy(self.req)
        bad["holdings"][-1]["security_id"] = bad["quotes"][-1]["security_id"] = "CUSIP.ZZ9999999"
        cases = [bad, dict(self.req, synthetic=False), dict(self.req, synthetic=1),
                 dict(self.req, op="packet"), dict(self.req, model="M"),
                 dict(self.req, year="2021"), dict(self.req, holdings=list(reversed(self.req["holdings"])))]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"stage"
            for req in cases:
                ans = adapter.process(req, path)
                self.assertEqual(ans["status"], "STOP")
                self.assertEqual(set(ans), {"issues", "status"})
                self.assertEqual(list(path.parent.iterdir()), [])

    def test_plan_must_match_before_verify(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"stage"
            res = adapter.process(self.req, path)
            self.assertEqual(res["status"], "OK")
            check = dict(self.req, op="verify")
            self.assertEqual(adapter.process(check, path)["issues"][0]["reason"], "NO_EXECUTION")
            different = dict(practice.no_exit(self.req), op="verify")
            old = adapter._r82.process(different, path)
            self.assertEqual(old["issues"][0]["reason"], "NO_EXECUTION")
            self.assertEqual(adapter.process(different, path)["issues"][0]["reason"], "plan digest")
            f = path/"input/holdings.csv"
            f.write_bytes(f.read_bytes()+b"\n")
            self.assertEqual(adapter.process(check, path)["issues"][0]["reason"], "file digest")

    def test_stage_without_market_observations(self):
        read = Path.read_bytes

        def guarded(path):
            if path.name.startswith("signals_"):
                raise AssertionError(path.name)
            return read(path)

        with patch.object(Path, "read_bytes", guarded), TemporaryDirectory() as tmp:
            path = Path(tmp)/"stage"
            req = deepcopy(self.req)
            self.assertEqual(adapter.process(req, path)["status"], "OK")
            self.assertEqual(req, self.req)
            self.assertEqual(adapter.process(req, path)["status"], "STOP")
            self.assertEqual(adapter.process(dict(req, op="verify"), path)["status"], "STOP")

    def test_return_and_time_cutoff(self):
        req = deepcopy(self.req)
        req["forecast"]["last_train_exit"] = req["date"]
        with self.assertRaises(self.kernel.common.Reject) as err:
            self.kernel.scenarios.matrices(("H", req["date"]), req["forecast"])
        self.assertEqual(err.exception.body["reason"], "training cutoff")
        for r in self.rows:
            if r["condition"] in ("last_exit_on_signal", "previous_snapshot_same_hash", "two_labels_swapped"):
                self.assertEqual(r["status"], "STOP")

    def test_mean_of_logs_independent_calculation(self):
        with localcontext() as ctx:
            ctx.prec = 65
            for y in run.YEARS:
                for m in "HB":
                    req = practice.fixture(run.training_data(ROOT, y), m, 1, self.kernel)
                    matrices = self.kernel.scenarios.matrices((m, req["signal"]), req["forecast"])
                    for mode, matrix in matrices.items():
                        total = D(0)
                        for row in matrix["rows"]:
                            r = list(map(D.from_float, row))
                            neutral = D(1)+sum(r, D(0))/D(20)
                            bias = (r[0]-r[1])/100
                            total += (neutral-bias).ln()-(neutral+bias).ln()
                        label = "/".join((y, req["signal"], m))
                        target = next(x for x in self.effects if x["case"] == label and x["mode"] == mode)
                        self.assertEqual(format(total*10000/60, ".18f"), target["wrong_minus_initial_log_bp"])
                        self.assertTrue(target["equal_simple"])
                        self.assertFalse(target["equal_product"])
                        self.assertEqual(target["equal_row_count"], 0)


class Minimal(unittest.TestCase):
    def test_two_columns_and_embedding(self):
        short, full = example.toy()
        self.assertEqual((short["rows"], short["columns"]), (1, 2))
        self.assertEqual((full["rows"], full["columns"]), (60, 16))
        self.assertEqual(short["min_initial"], "501/500")
        self.assertEqual(short["min_swapped"], "499/500")
        for item in (short, full):
            expected = 10000*(D(499)/501).ln()
            self.assertLess(abs(D(item["wrong_minus_initial_log_bp"])-expected), D("5e-19"))
            self.assertEqual(D(item["coherent_minus_initial_log_bp"]), 0)

    def test_equal_weights_or_equal_products(self):
        a = (Q(1, 10), Q(-1, 10))
        same = example.compare("fixed", "exact", [a], (Q(1, 20),)*2)
        cancel = example.compare("cancel", "exact", [a, example.exchange(a)], example.PAIR)
        self.assertEqual(same["equal_row_count"], 1)
        self.assertEqual(cancel["equal_row_count"], 0)
        self.assertTrue(cancel["equal_product"])
        self.assertEqual(D(cancel["wrong_minus_initial_log_bp"]), 0)

    def test_log_domain(self):
        with self.assertRaises(ValueError):
            example.multipliers([(-1, -1)], (Q(1, 2),)*2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
