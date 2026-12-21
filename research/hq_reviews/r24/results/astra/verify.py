"""Повтор из корня клона и проверка независимых свидетельств"""
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROLE = Path(__file__).resolve().parent
HQ = ROLE.parents[1]
INPUT = HQ/"inputs"
CHECKS = ROLE/"checks"


def require(condition, label):
    if not condition:
        raise ValueError(label)


def run(program, *args, expected=0, no_site=False):
    flags = ["-I", "-B"] + (["-S"] if no_site else [])
    proc = subprocess.run([sys.executable, *flags, program, *args], capture_output=True, text=True)
    require(proc.returncode == expected, (program.name, proc.returncode, proc.stdout, proc.stderr))
    return proc.stdout


def snapshot(script, name, *args):
    data = json.loads(run(script, *args, no_site=True))
    require(data == json.loads((CHECKS/name).read_bytes()), name)
    print("PASS", name)


def damaged_copy(work):
    # Удаление подачи первого сигнала должно остановить его до присвоения Q=0
    source = shutil.copytree(INPUT, work/"damaged")
    lines = (source/"orders.csv").read_bytes().splitlines(keepends=True)
    require(b"2019-12-31" in lines[1], "mutation key")
    (source/"orders.csv").write_bytes(b"".join(lines[:1]+lines[2:]))
    dest = work/"stopped"
    run(ROLE/"run.py", source, dest, expected=2)
    report = json.loads((dest/"result.json").read_bytes())
    require(report["status"] == "STOP" and report["complete"] == ["2020-01-31"]
            and [r["key"] for r in report["errors"]] == ["orders.csv", "2019-12-31"]
            and not list(dest.glob("*.csv")), report)
    for name in json.loads((ROLE/"result.json").read_bytes())["sha256"]:
        with (ROLE/name).open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream)
            header = next(reader)
            i = header.index("execution")
            expected = [header]+[r for r in reader if r[i] == "2020-02-03"]
        with (dest/"partial"/name).open(encoding="utf-8", newline="") as stream:
            require(list(csv.reader(stream)) == expected, ("partial", name))
    print("PASS missing order -> STOP 2019-12-31, unchanged 2020-01-31")


def verify(work):
    for name, digest in json.loads((ROLE/"inputs.json").read_bytes())["sha256"].items():
        require(sha256(Path(name).read_bytes()).hexdigest() == digest, name)
    run(HQ/"test_prepare.py", no_site=True)
    print(run(HQ/"prepare.py", no_site=True).strip())
    run(ROLE/"test_astra.py")
    print("PASS test_prepare.py and test_astra.py")
    for test in ("synthetic_math.py", "synthetic_cash.py"):
        print(run(ROLE/test, ROLE).strip())
    out = work/"out"
    result = run(ROLE/"run.py", INPUT, out)
    require(result == (CHECKS/"first.log").read_text(encoding="utf-8"), "first.log")
    info = json.loads((ROLE/"result.json").read_bytes())
    require(info["status"] == "PASS" and not info["errors"] and len(info["sha256"]) == 8, "status")
    require({f.name for f in out.iterdir()} == set(info["sha256"]) | {"result.json"}, "outputs")
    for f in out.iterdir():
        require(f.read_bytes() == (ROLE/f.name).read_bytes(), f.name)
        if f.suffix == ".csv":
            require(sha256(f.read_bytes()).hexdigest() == info["sha256"][f.name], f.name)
    print("PASS exact match of 8 CSV, result.json and first.log")
    for kind in ("math", "cash"):
        script = ROLE/("audit_"+kind+".py")
        snapshot(script, "audit_"+kind+".json", INPUT, out)
        snapshot(CHECKS/(kind+"_mutations.py"), kind+"_mutations.json", script, INPUT, out)
    snapshot(CHECKS/"audit_prefixes.py", "prefixes.json", ROLE, INPUT, out)
    snapshot(CHECKS/"review.py", "review.json", INPUT, out)
    damaged_copy(work)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        verify(Path(work))
    print("PASS R24 Astra")
