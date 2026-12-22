"""Один совместный повтор выходов R26 в пустую папку"""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def files(folder):
    return {f.relative_to(folder): sha256(f.read_bytes()).digest()
            for f in folder.rglob("*") if f.is_file()}


def replay(destination):
    parts = json.loads((HERE / "inputs.json").read_text())["roles"]
    destination.mkdir()
    total = 0
    for role, part in parts.items():
        path = ROOT / part["path"]
        tree = subprocess.check_output(
            ["git", "rev-parse", "HEAD:" + part["path"]], cwd=ROOT, text=True).strip()
        if tree != part["tree"]:
            raise ValueError((role, "tree", tree))
        out = destination / role
        proc = subprocess.run([sys.executable, "-I", "-B", path / "run.py", ROOT, out],
                              cwd=ROOT, capture_output=True)
        (destination / (role + ".log")).write_bytes(proc.stdout + proc.stderr)
        expected, actual = files(path / "output"), files(out)
        changed = sorted(str(f) for f in expected.keys() | actual.keys()
                         if expected.get(f) != actual.get(f))
        if proc.returncode or changed or not expected:
            raise ValueError((role, proc.returncode, changed))
        total += len(expected)
        print(role, "MATCH", len(expected), flush=True)
    print("MATCH", total, "files")


if __name__ == "__main__":
    replay(Path(sys.argv[1]).resolve())
