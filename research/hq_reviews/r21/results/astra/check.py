"""Reproduce the published regression and adversarial tests from a clean checkout."""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c
from compare import report
from prepare import ROOT
from proof import cell


def call(script, *args, expected=0):
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(c.HERE/script),
                           *map(str, args)], cwd=ROOT, capture_output=True)
    if proc.returncode != expected:
        raise RuntimeError(script+" returned "+str(proc.returncode)+" "+proc.stderr.decode(errors="replace"))
    return proc.stdout.replace(b"\r\n", b"\n")


def boundaries():
    key = ("synthetic", "cell")
    step, tiny = Q(1, 100), Q(1, 10**30)
    def trial(l, h):
        cases = {m: {"face": "buy", "bounds": [l, h]} for m in c.MODES}
        return cell(key, 0, Q(1), Q(100), cases)
    checks = []
    for value, n in [(Q(0), 0), (7*step-tiny, 6), (7*step, 7), (7*step+tiny, 7), (8*step, 8)]:
        got = trial(value, value)
        c.require(got == ("CELL", n), key, "wrong boundary")
        checks.append(dict(shares=value/step, quantity=n))
    try:
        trial(7*step, 8*step)
    except c.Reject as exc:
        c.require(exc.code == 3, key, "uncertain boundary status")
        return {"points": checks, "right_endpoint": exc.body}
    raise ValueError("closed endpoint admitted")


def partial(inputs, outputs, tmp):
    # Break one proof only. No FE trades or state propagation.
    bad = tmp/"bad"
    shutil.copytree(inputs, bad)
    key = "H_2019-12-31"
    file = bad/key/"witness.json"
    d = c.read_json(file)
    d["cases"].pop()
    file.write_bytes(c.encode(d))
    run = tmp/"partial"
    call("batch.py", bad, run, expected=3)
    result = c.read_json(run/"batch.json")
    c.require([r["status"] for r in result] == ["UNKNOWN", "PASS", "PASS", "PASS"]
              and not (run/key/"targets.csv").exists(), (key,), "failure was not isolated")
    for item in result[1:]:
        g = item["group"]
        for name in ("targets.csv", "matrices.json", "proof.json"):
            c.require((run/g/name).read_bytes() == (outputs/g/name).read_bytes(), (g, name), "contamination")
    return result


def repeat(tmp):
    inputs, outputs = tmp/"input", tmp/"output"
    call("prepare.py", inputs)
    call("batch.py", inputs, outputs)
    files = report(inputs, outputs)
    files["batch.json"] = (outputs/"batch.json").read_bytes()
    input_hashes = {}
    for group in c.GROUPS:
        label = "_".join(group)
        path = outputs/label
        input_hashes[label] = {p.name: c.digest(p.read_bytes()) for p in sorted((inputs/label).iterdir())}
        for name in ("targets.csv", "matrices.json", "proof.json"):
            files["cases/"+label+"/"+name] = (path/name).read_bytes()
    files["prepared_sha256.json"] = c.encode(input_hashes)
    files["synthetic.json"] = c.encode(dict(boundaries=boundaries(), independent=partial(inputs, outputs, tmp)))
    for topic, amount in (("proof", 5), ("gate", 31)):
        raw = call("review_"+topic+".py", inputs, outputs)
        note = json.loads(raw)
        c.require(note["status"] == "PASS" and len(note["rejected"]) == amount, (topic,), "review")
        if topic == "gate":
            c.require(Counter(v["status"] for v in note["rejected"].values()) ==
                      {"STOP": 21, "UNKNOWN": 10}, (topic,), "negative statuses")
        print("PASS", topic, amount, "mutations")
        files["review_"+topic+".json"] = raw
    files["outputs.json"] = c.encode({k: c.digest(b) for k, b in files.items()})
    return files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="materialize the fixed release")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        result = repeat(Path(work))
    for k, b in result.items():
        path = c.HERE/k
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b)
        c.require(path.read_bytes() == b, (k,), "different output bytes")
    print("PASS", sys.version.split()[0], "4 snapshots, 8 matrices, 16 proofs, 70/70, 4 HOLD, 66 CELL")
    print("Files", len(result), "outputs.json", c.digest(result["outputs.json"]))


if __name__ == "__main__":
    main()
