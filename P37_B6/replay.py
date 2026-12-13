"""Replay B6 in an LF worktree. No network or edits to previous releases."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path("P37_B6")


def checked_inputs():
    sums = HERE / "SHA256SUMS"
    if sums.is_file():
        for line in sums.read_text(encoding="utf-8").splitlines():
            digest, file = line.split()
            assert hashlib.sha256(Path(file).read_bytes()).hexdigest() == digest, file
        print("B6 SHA256SUMS OK")
    entries = json.loads((HERE / "inputs.json").read_bytes())["inputs"]
    assert len(entries) == len({row["local"] for row in entries}) == 58
    probe = None
    for row in entries:
        local = Path(row["local"])
        if local.is_file():
            data = local.read_bytes()
        else:
            assert local.parts[0] in ("..", "pinned"), local
            ref = row["revision"] + ":" + row["path"]
            data = subprocess.check_output(["git", "show", ref])
        assert hashlib.sha256(data).hexdigest() == row["sha256"], local
        header = f"blob {len(data)}\0".encode()
        assert hashlib.sha1(header+data).hexdigest() == row["blob"], local
        if row["local"] == "../hq/probe_b6.py":
            probe = data
    assert probe is not None
    print("58 inputs: SHA-256 + Git blob OK")
    return probe


def run(path):
    return subprocess.check_output([sys.executable, "-B", str(path.resolve())]).replace(
        b"\r\n", b"\n")


def scale():
    original = list(csv.DictReader(io.StringIO((HERE / "benchmark.csv").read_text())))
    measured = list(csv.DictReader(io.StringIO(run(HERE / "benchmark.py").decode())))
    assert len(original) == len(measured) == 8
    for old, new in zip(original, measured):
        for col in ("elapsed_ns", "peak_bytes"):
            assert int(old.pop(col)) > 0 and int(new.pop(col)) > 0
        assert old == new, (old, new)
    print("8 benchmark rows: all deterministic fields OK")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", action="store_true")
    args = parser.parse_args()
    probe = checked_inputs()
    baseline = run(Path("P37_B5/replay.py"))
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "probe_b6.py"
        path.write_bytes(probe)
        baseline += run(path)
    assert baseline == (HERE / "baseline.log").read_bytes()
    print("B5 and six HQ controls OK")
    report = run(HERE / "verify.py")
    assert report == (HERE / "verify.log").read_bytes()
    print("B6 exact fixtures OK")
    if args.scale:
        scale()
