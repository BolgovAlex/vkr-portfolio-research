"""Сверка входов до запуска. В корне чистой копии с LF, Python >= 3.10."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path("P37_B5")


def check(receipt):
    for line in receipt.read_text(encoding="utf-8").splitlines():
        expected, path = line.split()
        assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected, path


def inputs():
    manifest = json.loads((HERE / "inputs.json").read_bytes())
    rows = manifest["inputs"]
    assert len(rows) == len({row["local"] for row in rows}) == 40
    for row in rows:
        path = Path(row["local"])
        if path.is_file():
            data = path.read_bytes()
        else:
            assert path.parent == Path("pinned")
            ref = row["revision"] + ":" + row["path"]
            data = subprocess.check_output(["git", "show", ref])
        assert hashlib.sha256(data).hexdigest() == row["sha256"], path
        header = f"blob {len(data)}\0".encode()
        assert hashlib.sha1(header + data).hexdigest() == row["blob"], path
        if row["local"] == "pinned/hq_b5_cube.py":
            cube = data
    print("40 inputs: SHA-256 + Git blob OK")
    return cube


def run(path, log=None):
    cmd = ["node", str(path)] if path.suffix == ".js" else [sys.executable, "-B", str(path)]
    data = subprocess.check_output(cmd).replace(b"\r\n", b"\n")
    if log is not None:
        assert data == log.read_bytes(), log
    return data


def baseline(cube):
    check(Path("P37_B4/SHA256SUMS"))
    report = ["B4 SHA256SUMS OK"]
    for script in ("P37_B4/verify.py", "P37_B4/reviewer.js", "pinned/hq_b5_cube.py"):
        path = Path(script)
        if path.parent == Path("pinned"):
            with tempfile.TemporaryDirectory() as root:
                temp = Path(root).resolve() / path.name
                temp.write_bytes(cube)
                data = run(temp)
            report.append(data.decode().strip())
        else:
            data = run(path, path.with_suffix(".log"))
        report.append(f"{script} exit 0 LF {hashlib.sha256(data).hexdigest()}")
    assert ("\n".join(report) + "\n").encode() == (HERE / "baseline.log").read_bytes()
    print("B4 and HQ baseline OK")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Запустите без -O")
    if (HERE / "SHA256SUMS").is_file():
        check(HERE / "SHA256SUMS")
        print("B5 SHA256SUMS OK")
    baseline(inputs())
    for name in ("reduction", "verify"):
        output = run(HERE / (name + ".py"), HERE / (name + ".log"))
        print(output.decode(), end="")
