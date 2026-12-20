"""Run official R20 commands, then exercise the public CLI on isolated mutations."""
import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
R20 = HERE.parents[1]
sys.path.insert(0, str(HERE))
from rules import MODES, OUTPUT, Q, Rejected, choice


def check(ok, label):
    if not ok:
        raise ValueError(label)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def blob(b):
    return hashlib.sha1(f"blob {len(b)}".encode()+b"\x00"+b).hexdigest()


def pins():
    spec = json.loads((HERE/"inputs.json").read_bytes())
    check(len(spec["input_files"]) == 9 and spec["check_only"] not in spec["input_files"], "scope")
    for path, digest in spec["data_blobs"].items():
        check(blob((ROOT/path).read_bytes()) == digest, path)
    for path, digest in spec["sha256"].items():
        check(sha((ROOT/path).read_bytes()) == digest, path)
    check(blob((R20/"role.py").read_bytes()) == spec["role_py_at_start"], "role.py")
    return spec


def unit_tests():
    key = ("synthetic", "threshold", "lot")
    step, tiny = Q(1, 100), Q(1, 10**30)
    def variants(l, r, m=None):
        return {mode: (l, r, m) for mode in MODES}
    def decide(cases):
        return choice(key, 7, Q(1), Q(100), cases)[:2]
    for at, q in ((Q(0), 0), (7*step-tiny, 6), (7*step, 7),
                  (7*step+tiny, 7), (8*step, 8)):
        check(decide(variants(at, at)) == ("CELL", q), "half-open boundary")
    check(decide(variants(7*step, 8*step-tiny)) == ("CELL", 7), "interior")
    clash = variants(7*step, 7*step)
    clash[MODES[-1]] = 7*step-tiny, 7*step-tiny, None
    tests = [clash, variants(7*step, 8*step), variants(7*step-tiny, 7*step),
             variants(7*step, 7*step, Q(0)), dict(list(clash.items())[:3])]
    for example in tests:
        try:
            decide(example)
        except Rejected as e:
            check(e.detail["status"] == "UNKNOWN", e.detail)
        else:
            raise ValueError("unresolved cell accepted")
    print("PASS boundaries, no epsilon, missing or conflicting modes")


def launch(script, *args, failure=False):
    cmd = [sys.executable, "-I"]
    if script.name == "role.py":
        cmd.append("-S")
    proc = subprocess.run(cmd+["-B", str(script), *map(str, args)], cwd=ROOT, capture_output=True)
    if failure:
        check(proc.returncode in (2, 3), ("bad rejection code", proc.returncode, proc.stderr))
        reason = json.loads(proc.stderr)
        check(reason["key"] and reason["reason"] and reason["status"] ==
              ("STOP" if proc.returncode == 2 else "UNKNOWN"), reason)
        return reason
    check(proc.returncode == 0, (script.name, proc.stderr, proc.stdout))
    print(proc.stdout.decode("utf-8").strip())


def challenges(inputs):
    name = "H_2020-01-31.json"
    h = json.loads((inputs/name).read_bytes())
    m = json.loads((inputs/"m_certificates.json").read_bytes())
    pep = "CUSIP.713448108"
    for label, fn in [
        ("missing representation", lambda d: d["cases"].pop()),
        ("duplicate representation", lambda d: d["cases"].append(d["cases"][0])),
        ("lambda sign", lambda d: d["cases"][0].update({"lambda": "-1"})),
        ("beta sign", lambda d: d["cases"][0]["beta"].__setitem__(5, "-1")),
        ("zero margin", lambda d: d["cases"][1]["margin"].__setitem__(pep, "0")),
        ("inflated margin", lambda d: d["cases"][0]["margin"].__setitem__(
            "CUSIP.704326107", d["cases"][0]["h_bounds"][0])),
        ("null face", lambda d: d["cases"][0]["face"].__setitem__(2, None)),
        ("wrong signal", lambda d: d["state"].update(day="2019-12-31")),
        ("foreign model", lambda d: d["state"].update(model="B")),
        ("wrong holding", lambda d: d["state"]["positions"][pep].update(held=28)),
        ("drop exit", lambda d: d["cases"][1]["current_weights"].pop()),
        ("matrix substitution", lambda d: d["matrices"]["once"][0].__setitem__(0, 1)),
        ("zero target", lambda d: d["cases"][0]["x_bounds"][0].__setitem__(1, "1/1000")),
    ]:
        d = json.loads(json.dumps(h))
        fn(d)
        yield label, name, json.dumps(d).encode()
    for label, fn in [
        ("M missing combination", lambda d: d.pop("once/exact")),
        ("M risk multiplier", lambda d: d["once/exact"].update(risk_multiplier="-1")),
        ("M no exit", lambda d: d["separate/exact"].update(exit_turnover="0")),
        ("M zero left margin", lambda d: d["once/exact"]["positions"][pep].update(hold_slack_left="0")),
        ("M wrong target units", lambda d: d["separate/exact"]["positions"][pep].update(weight="28")),
        ("M negative lower", lambda d: d["once/exact"]["positions"]["CUSIP.018802108"].update(
            lower_multiplier="-1")),
    ]:
        d = json.loads(json.dumps(m))
        fn(d["2020-01-31"]["combinations"])
        yield label, "m_certificates.json", json.dumps(d).encode()
    for fname in ("instruments.csv", "balances.csv", "markowitz_evidence.csv", "kelly_evidence.csv"):
        original = (inputs/fname).read_bytes()
        rows = original.splitlines(keepends=True)
        yield "duplicate "+fname, fname, original+rows[1]
        yield "missing "+fname, fname, b"".join(rows[:-1])
    original = (inputs/"instruments.csv").read_bytes()
    for label, new in (("fractional position", b"1/2"), ("negative holding", b"-1")):
        yield label, "instruments.csv", original.replace(b",0,", b","+new+b",", 1)


def main():
    spec = pins()
    unit_tests()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        inputs, out = base/"input", base/"out"
        tool = R20/"role.py"
        launch(tool, "prepare", "astra", inputs)
        check({p.name for p in inputs.iterdir()} == {Path(p).name for p in spec["input_files"]}, "files")
        launch(HERE/"run.py", inputs, out)
        launch(tool, "check", "astra", out)
        actual = (out/OUTPUT).read_bytes()
        check(actual == (HERE/OUTPUT).read_bytes(), "independent projection byte mismatch")
        with io.StringIO(actual.decode()) as f:
            rows = list(csv.DictReader(f))
        check(len(rows) == 106 and sum(r["rule_status"] == "HOLD" for r in rows) == 8,
              "archive counts")
        launch(HERE/"run.py", inputs, out, failure=True)
        check(actual == (out/OUTPUT).read_bytes(), "overwritten result")
        rejected = {}
        for label, name, changed in challenges(inputs):
            target = inputs/name
            old = target.read_bytes()
            check(changed != old, label+" no mutation")
            destination = base/"invalid"
            try:
                target.write_bytes(changed)
                rejected[label] = launch(HERE/"run.py", inputs, destination, failure=True)
                check(not destination.exists(), label+" partial output")
            finally:
                target.write_bytes(old)
        print(json.dumps(rejected, sort_keys=True))
        print("PASS", len(rejected), "rejected mutations, output collision rejected", sha(actual))


if __name__ == "__main__":
    main()
