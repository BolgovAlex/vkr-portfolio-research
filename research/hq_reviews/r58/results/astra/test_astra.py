"""Авторские проверки контракта, точных границ и обоих читателей прогнозов"""
import csv
import hashlib
import importlib.util
import json
import struct
import subprocess
import sys
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
HQ = ROOT / "research/hq_reviews"
OUT = Path(sys.argv.pop(1)).resolve() if __name__ == "__main__" and len(sys.argv) > 1 else HERE / "output"
spec = importlib.util.spec_from_file_location("r58_astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("r58_astra_run")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
adapter = run.load(HERE / "adapter.py")
bounds = run.load(HERE / "bounds.py")


def read(name):
    with (OUT / name).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def example():
    return json.loads((OUT / "example.json").read_bytes())


def determinant(rows):
    """Целочисленная проверка минора методом Барейса после общего масштабирования"""
    power = max(x.denominator for row in rows for x in row)
    a = [[int(x*power) for x in row] for row in rows]
    prev = sign = 1
    n = len(rows)
    for i in range(n-1):
        j = next(j for j in range(i, n) if a[j][i])
        if i != j:
            a[i], a[j] = a[j], a[i]
            sign *= -1
        for k in range(i+1, n):
            for l in range(i+1, n):
                dividend = a[k][l]*a[i][i] - a[k][i]*a[i][l]
                a[k][l], remain = divmod(dividend, prev)
                if remain:
                    raise ArithmeticError("noninteger elimination")
        prev = a[i][i]
    return Q(sign*a[-1][-1], power**n)


class Contract(unittest.TestCase):
    def assert_issue(self, req, expected):
        before = deepcopy(req)
        resp = adapter.process(req)
        self.assertEqual(req, before)
        self.assertEqual(resp["status"], expected, resp.get("issues"))
        self.assertTrue(resp["issues"])
        for error in resp["issues"]:
            for f in ("key", "reason"):
                self.assertIsInstance(error[f], str)
                self.assertTrue(error[f])
        self.assertFalse({"forecast", "matrix_sha256"} & resp.keys())

    def test_isolated_interface(self):
        item = example()
        req, resp = item["request"], item["response"]
        self.assertEqual(set(item), {"request", "response"})
        self.assertEqual((req["date"], req["model"], req["op"]), ("2020-03-31", "H", "forecast"))
        self.assertEqual(len(req["universe"]), 39)
        self.assertEqual(len(resp["diagnostics"]), 16)
        self.assertTrue(all(x["reason"] == "UNKNOWN" for x in resp["diagnostics"]))
        for field in ("universe", "forecasts", "intervals"):
            req[field].reverse()
        before = deepcopy(req)
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            self.assertEqual(adapter.process(req), resp)
            self.assertEqual(adapter.process(dict(req, model="M")), resp)
        self.assertEqual(req, before)
        self.assert_issue(dict(req, model="B"), "STOP")
        self.assert_issue(dict(req, execution=[]), "STOP")

    def test_missing_and_duplicate(self):
        for name in ("universe", "forecasts", "intervals"):
            for action, status in (("absent", "UNKNOWN"), ("drop", "UNKNOWN"), ("dup", "STOP")):
                req = example()["request"]
                idx = next(i for i, r in enumerate(req[name]) if r.get("active", "1") == "1")
                if action == "absent":
                    del req[name]
                elif action == "drop":
                    req[name].pop(idx)
                else:
                    req[name].append(req[name][idx].copy())
                with self.subTest(name=name, action=action):
                    self.assert_issue(req, status)
        req = example()["request"]
        req["forecasts"][1]["q50"] = ""
        self.assert_issue(req, "UNKNOWN")

    def test_lookahead_and_bad_rows(self):
        for source, field, value in (
            ("forecasts", "last_train_exit", "2020-03-31"), ("forecasts", "training_end", "2020-04-01"),
            ("forecasts", "training_rows", "1"), ("forecasts", "books", "B"),
            ("forecasts", "ordinal", "2"), ("forecasts", "security_id", "X"),
            ("forecasts", "q50", "NaN"), ("forecasts", "q95", "inf"), ("forecasts", "q05", "-1.01"),
            ("forecasts", "q05", "1"), ("forecasts", "q50", True),
            ("intervals", "exit", "2020-03-31"), ("intervals", "entry", "2014-12-01"),
            ("intervals", "weight", "1/59"), ("intervals", "rank_01", "61"),
            ("intervals", "scenario", "2"), ("intervals", "days_before_signal", "1"),
            ("universe", "signal", "2020-04-30"), ("universe", "active", "2")):
            with self.subTest(source=source, field=field, value=value):
                req = example()["request"]
                req[source][0][field] = value
                self.assert_issue(req, "STOP")
        req = example()["request"]
        req["intervals"][4]["rank_16"] = req["intervals"][8]["rank_16"]
        self.assert_issue(req, "STOP")
        req = example()["request"]
        for r in req["forecasts"]:
            r["last_train_exit"] = req["date"]
        req["intervals"][-1]["exit"] = req["date"]
        self.assert_issue(req, "STOP")

    def test_ordinal_not_lexical(self):
        ex = example()
        req = ex["request"]
        old = ex["response"]["forecast"]["ids"][0]
        for field in ("forecasts", "universe"):
            for r in req[field]:
                if r["security_id"] == old:
                    r["security_id"] = "ZZZ"
        response = adapter.process(req)
        self.assertEqual(response["forecast"]["ids"][0], "ZZZ")
        self.assertEqual(response["matrix_sha256"], ex["response"]["matrix_sha256"])

    def test_synthetic_quantiles(self):
        req = example()["request"]
        for r in req["forecasts"]:
            r.update(q05="-1", q50="-1", q95="-1")
        result = adapter.process(req)
        self.assertEqual(set(result["matrix_sha256"].values()),
                         {hashlib.sha256(struct.pack("<d", -1.0)*960).hexdigest()})
        for r in req["forecasts"]:
            r.update(q05="0", q50="0", q95="1e308")
        self.assert_issue(req, "STOP")

    def test_r22_and_markowitz_readers(self):
        # Старый модуль импортирует common без префикса, поэтому читатели изолированы
        script = """
import csv, json, struct, hashlib, sys
from pathlib import Path
out, reader = map(Path, sys.argv[1:])
sys.path.insert(0, str(reader))
import scenarios
with (out/'summary.csv').open() as src:
    summary = list(csv.DictReader(src))
seen = 0
for r in summary:
    if r['interp'] != 'once':
        continue
    doc = json.loads((out/r['forecast']).read_bytes())
    if reader.name=='astra':
        m = scenarios.matrices((r['books'][0],r['signal']),doc)
        hashes = {k:v['sha256'] for k,v in m.items()}
    elif r['books']=='HM':
        names, m = scenarios.build(doc,r['signal'],doc['ids'])
        hashes = {k:hashlib.sha256(struct.pack('<960d',*(x for row in v for x in row))).hexdigest()
                  for k,v in m.items()}
    else:
        continue
    expected = {t['interp']:t['matrix_sha256'] for t in summary if t['forecast']==r['forecast']}
    if hashes != expected:
        raise ValueError(r['forecast'])
    seen += len(hashes)
print(seen)
"""
        for reader, count in (("r22/results/astra", 48), ("r21/results/sol_1", 24)):
            got = subprocess.check_output([sys.executable, "-I", "-B", "-c", script,
                                           str(OUT), str(HQ / reader)], text=True)
            self.assertEqual(int(got), count)


class Proof(unittest.TestCase):
    def test_degenerate_and_near_singular(self):
        self.assertEqual(bounds.affine([[1., 1.], [1., 1.]])["rank"], 0)
        self.assertEqual(bounds.affine([[1, 0], [1, 1], [1, 2]])["rank"], 1)
        self.assertEqual(bounds.affine([[0, 0], [1, 1], [1, 1+2**-52]])["rank"], 2)
        self.assertEqual(bounds.worst([[.1]*16]), (1, 1, []))
        self.assertEqual(bounds.worst([[-1]*16]*2), (1, Q(1, 5), list(range(8))))
        self.assertEqual(bounds.worst([[0, -.5, .25, -1]]), (1, Q(17, 20), [3, 1]))
        self.assertEqual(bounds.floor18(Q(1, 3)), "0.333333333333333333")

    def test_all_certificates(self):
        rows = read("summary.csv")
        certs = json.loads((OUT / "certificates.json").read_bytes())
        self.assertEqual((len(rows), len(certs), len(set(r["forecast"] for r in rows))), (48, 48, 24))
        self.assertEqual(len({(r["signal"], r["method"], r["interp"]) for r in rows}), 48)
        for r, cert in zip(rows, certs, strict=True):
            with self.subTest(file=r["file"]):
                for key in ("signal", "method", "interp", "books"):
                    self.assertEqual(cert[key], r[key])
                with (OUT / r["file"]).open() as stream:
                    ids, *values = list(csv.reader(stream))
                doc = json.loads((OUT / r["forecast"]).read_bytes())
                self.assertEqual(ids, doc["ids"])
                self.assertEqual([r[k] for k in ("origin", "entry", "exit")],
                                 doc["intervals"][cert["scenario"]-1])
                self.assertLessEqual(r["exit"], doc["last_train_exit"])
                self.assertLess(doc["last_train_exit"], r["signal"])
                self.assertEqual((len(values), set(map(len, values))), (60, {16}))
                raw = b"".join(struct.pack("<d", float(x)) for line in values for x in line)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), r["matrix_sha256"])
                self.assertEqual((OUT / r["file"]).read_bytes(), (ROOT / run.SOURCE / r["file"]).read_bytes())
                mat = [[Q(float(x)) for x in row] for row in values]
                minor = cert["minor"]
                self.assertEqual((minor["rank"], minor["base"], r["affine_rank"]), (16, 1, "16"))
                self.assertEqual(sorted(minor["columns"]), list(range(1, 17)))
                self.assertEqual(len(set(minor["rows"])), 16)
                block = [[mat[i-1][j-1] - mat[0][j-1] for j in minor["columns"]] for i in minor["rows"]]
                det = determinant(block)
                self.assertNotEqual(det, 0)
                self.assertEqual(det, Q(minor["determinant"]))
                vec = list(map(Q, cert["vector_no_fee"]))
                self.assertTrue(all(0 <= x <= Q(1, 10) for x in vec) and sum(vec) <= Q(4, 5))
                self.assertEqual(set(cert["support"]), {sid for sid, v in zip(ids, vec) if v})
                m = Q(cert["gross_no_fee"])
                active = mat[cert["scenario"]-1]
                self.assertEqual(1 + sum(x*v for x, v in zip(active, vec, strict=True)), m)
                # Двойственная оценка на каждой строке, без выбора весов
                for row in mat:
                    t = max(Q(), -sorted(row)[7])
                    self.assertGreaterEqual(1 - 4*t/5 + sum(min(Q(), v+t) for v in row)/10, m)
                self.assertGreaterEqual(m, Q(1, 5))
                for label, c in (("exact", Q(1)), ("binary64", 1+Q(1, 2**52))):
                    name = "lower_" + label + "_current"
                    lower = Q(cert[name])
                    self.assertEqual(lower*Q(50012, 50000), m*(1-Q(3, 10000)*c))
                    self.assertTrue(0 < Q(r[name]) <= lower < Q(r[name])+Q(1, 10**18))

    def test_fee_equality_and_overlap(self):
        # Старая позиция на выбывших бумагах дает равенство на искусственной строке
        f = Q(3, 10000)
        x = (1-f)/(10+8*f)
        after = 1-f*(1+8*x)
        self.assertEqual(10*x, after)
        self.assertEqual(after-8*x, bounds.lower(Q(1, 5), 1))
        self.assertGreater(1-f*(1-8*x)-8*x, bounds.lower(Q(1, 5), 1))

    def test_control_and_interpolation(self):
        cert = {(r["signal"], r["method"], r["interp"]): r
                for r in json.loads((OUT / "certificates.json").read_bytes())}
        comparison = read("interpolation.csv")
        self.assertEqual(len(comparison), 24)
        for item in comparison:
            key = item["signal"], item["method"]
            a, b = [cert[(*key, mode)] for mode in ("separate", "once")]
            for field in ("gross_no_fee", "lower_binary64_current", "lower_exact_current"):
                change = Q(b[field])-Q(a[field])
                self.assertEqual(change, Q(item["delta_" + field.split("_", 1)[1]]))
                self.assertLessEqual(abs(change), Q(item["uniform_bound"]))
        control = read("control_0331.csv")
        self.assertEqual(len(control), 6)
        for item in control:
            account = json.loads((HQ / "r58/inputs/annual" / (item["model"]+".json")).read_bytes())
            money = account["cash_micro"] + sum(x["amount_micro"] for x in account["rights"]+account["unsettled"])
            self.assertEqual(Q(item["current_exact"]), 1-Q(money, account["nav_micro"]))
            c = cert[item["signal"], item["method"], item["interp"]]
            self.assertGreater(Q(item["lower_both_floor"]), Q(c["lower_exact_current"]))

    def test_hashes_and_limits(self):
        hashes = run.checksums(OUT / "sha256.txt")
        self.assertEqual(set(hashes), {f.relative_to(OUT) for f in OUT.rglob("*")
                                       if f.is_file() and f.name != "sha256.txt"})
        for base, checks in [(ROOT, run.checksums(OUT / "inputs.sha256")), (OUT, hashes)]:
            for path, digest in checks.items():
                self.assertEqual(run.sha(base / path), digest)
        status = json.loads((OUT / "status.json").read_bytes())
        self.assertEqual((status["annual_calls"], status["trades"], status["annual_slots"],
                          status["strict"], status["release_at_utc"]), (0, 0, "NOT_GRANTED", "STOP", "UNKNOWN"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
