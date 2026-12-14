"""Replay from a clean LF checkout. No network. Small oracle precedes scale runs."""
import argparse
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "ab52428e8c2cb906c79a1198e3073e404753ac54a5d57198f6500c8c2b40e6b0"


def inputs():
    manifest = (HERE / "inputs.json").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("manifest mismatch")
    checked = {}
    for entry in json.loads(manifest):
        rel = entry["local"]
        path = ROOT / rel
        if path.is_file():
            data = path.read_bytes()
        else:
            data = subprocess.check_output(
                ["git", "show", entry["revision"]+":"+entry["path"]],
                cwd=ROOT, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
        if (sha256(data).hexdigest() != entry["sha256"]
                or sha1(f"blob {len(data)}\0".encode()+data).hexdigest() != entry["blob"]):
            raise ValueError(rel)
        checked[rel] = data
    if len(checked) != 10:
        raise ValueError("input count")
    return checked


def run(path, *args):
    return subprocess.check_output([sys.executable, "-B", str(path.resolve()), *args],
                                   cwd=ROOT).replace(b"\r\n", b"\n")


def replay(quick):
    if not __debug__:
        raise RuntimeError("Run without -O")
    sums = HERE / "SHA256SUMS"
    if sums.is_file():
        for line in sums.read_text(encoding="utf-8").splitlines():
            h, name = line.split()
            assert sha256((ROOT / name).read_bytes()).hexdigest() == h, name
        print("B8 SHA256SUMS OK")
    raw = inputs()
    print("10 inputs: SHA-256 + Git blob OK")
    with tempfile.TemporaryDirectory() as work:
        probe = Path(work)/"probe_b8.py"
        probe.write_bytes(raw["../hq/probe_b8.py"])
        result = run(probe)
        assert result == (HERE / "hq.log").read_bytes()
        print(result.decode().strip())
        assert run(HERE/"check.py") == (HERE/"check.log").read_bytes()
        pair = run(HERE/"two_rows.py")
        assert sha256(pair).hexdigest() == (
            "f2b6a0d37d692ae37a54d9e829ec051f90aca004d9c02ccc0c2afcf7df801552")
        print("exact fixtures, integrity and two public rows OK")
        if quick:
            return
        output = Path(work)/"cases"
        hashes, timing = run(HERE/"scale.py", "build", str(output)).splitlines()
        assert json.loads(hashes) == json.loads((HERE / "anchors.json").read_bytes())
        print(timing.decode())
        expected = json.loads((HERE/"results.json").read_bytes())
        for level in ("2", "4"):
            row, timing = run(HERE/"scale.py", level, str(output)).splitlines()
            assert json.loads(row) == expected[level]
            print(level, "retained", expected[level]["retained"], timing.decode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    replay(parser.parse_args().quick)
