"""Проверка переносимого результата без импорта координатора, решателей и входов штаба как кода"""
import csv
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r34.results.astra.pins import HQ, INPUTS, ROOT, SPEC, PIN, digest, read, rows

OUT = Path(__file__).with_name("output")


def csv_rows(name):
    with (OUT/name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))+"\n").encode()


class Output(unittest.TestCase):
    def test_hashes_and_budget(self):
        status = json.loads((OUT/"result.json").read_bytes())
        self.assertEqual(status["status"], "PASS")
        self.assertEqual({p.name for p in OUT.iterdir()},
                         {"jobs.csv", "cases.csv", "commands.json", "refusals.csv", "result.json"})
        self.assertEqual(set(status["sha256"]), {"jobs.csv", "cases.csv", "commands.json", "refusals.csv"})
        for name, pin in status["sha256"].items():
            data = (OUT/name).read_bytes()
            self.assertEqual(digest(data), pin)
            self.assertNotIn(str(ROOT).encode(), data)
        for key in ("searches", "new_trades", "annual_paths", "decisions", "certificates"):
            self.assertEqual(status[key], 0)
        self.assertEqual(status["authorization"], "NOT_GRANTED")
        self.assertEqual(status["fe_progression"], "STOP")
        self.assertEqual(status["actual_credit"], "UNKNOWN")
        refusals = csv_rows("refusals.csv")
        self.assertEqual(len(refusals), 29)
        self.assertEqual(len({(r["slot"], r["test"]) for r in refusals}), len(refusals))
        self.assertTrue(all(r["searches"] == "0" and r["test_status"] == "PASS"
                            and r["status"] in ("UNKNOWN", "STOP") for r in refusals))
        for test in ("SHARE", "FORECAST", "BOOK", "OLD_PROOF", "RESEALED", "MATRIX"):
            self.assertEqual({r["model"] for r in refusals if r["test"] == test and r["status"] == "STOP"}, set("HBM"))

    def test_receipts(self):
        jobs = csv_rows("jobs.csv")
        cases = csv_rows("cases.csv")
        desc = json.loads((OUT/"commands.json").read_bytes())
        self.assertEqual([r["slot"] for r in jobs], ["7", "8", "9"])
        self.assertEqual(len(cases), 12)
        self.assertEqual(set(desc), {"7", "8", "9"})
        forecasts = [r for r in rows(ROOT, HQ/"r26/results/astra/output/intake.csv") if r["signal"] == "2020-02-28"]
        env = read(ROOT, HQ/"r25/environment.json")
        for job, ref in zip(jobs, rows(ROOT, INPUTS/"next.csv"), strict=True):
            for k,v in ref.items():
                if k not in ("previous", "binding"):
                    self.assertEqual(job[k], v)
            self.assertEqual(job["previous_slot"], ref["previous"])
            self.assertEqual((job["mode"], job["status"], job["runtime_status"], job["submission"]),
                             ("OWN", "PASS", "UNKNOWN", "STOP"))
            self.assertEqual((job["active"], job["scenarios"], job["representations"]), ("16", "60", "4"))
            model, slot = job["model"], job["slot"]
            inv = read(ROOT, INPUTS/f"{model}.inventory.json")
            self.assertTrue(digest(inv) == job["ledger_sha256"] == job["bound_sha256"] == ref["inventory_sha256"])
            cmd = desc[slot]
            self.assertEqual(cmd["manifest_sha256"], PIN)
            self.assertEqual(digest(canonical(cmd)), job["command_sha256"])
            self.assertEqual(cmd["environment_sha256"], digest(env))
            self.assertEqual(cmd["environment"]["runtime"], json.loads(env))
            self.assertEqual(set(cmd["environment"]["threads"].values()), {"1"})
            self.assertFalse(cmd["executed"])
            self.assertFalse(any(Path(arg).is_absolute() for arg in cmd["command"]))
            self.assertEqual(cmd["authorization"], "NOT_GRANTED")
            self.assertEqual(cmd["packet_lock_sha256"], ref["packet_lock_sha256"])
            self.assertEqual(cmd["input_sha256"], json.loads(inv)["hashes"])
            for name,sha in cmd["input_sha256"].items():
                self.assertEqual(sha, job[name.split(".")[0]+"_sha256"])
            for name,src in cmd["source_paths"].items():
                self.assertEqual(cmd["files_sha256"][name], SPEC["sha256"][src])
            expected, = [f for f in forecasts if f["model"] == model]
            self.assertEqual(expected["order_sha256"], job["order_sha256"])
            control = [r for r in rows(ROOT, HQ/"r25/results/astra/matrices.csv")
                       if r["signal"] == ref["signal"] and r["method"] == job["method"]]
            subset = [r for r in cases if r["slot"] == slot]
            self.assertEqual([(r["interpolation"],r["current"]) for r in subset],
                             [(i,c) for i in ("separate", "once") for c in ("exact", "binary64")])
            for case in subset:
                for key in ("model", "signal", "order_sha256", "command_sha256", "authorization", "searches", "status"):
                    self.assertEqual(case[key], job[key])
                mode = case["interpolation"]
                matrix, = [r for r in control if r["interp"] == mode]
                self.assertEqual(case["matrix_file_sha256"], matrix["file_sha256"])
                self.assertTrue(case["matrix_sha256"] == expected[mode+"_sha256"] == matrix["matrix_sha256"])


if __name__ == "__main__":
    if len(sys.argv) == 2:
        OUT = Path(sys.argv.pop(1))
    unittest.main()
