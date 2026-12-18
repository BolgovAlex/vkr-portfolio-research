"""Replay the three original HQ scripts with the exact Git inputs. No network."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DIRS = {"f434": "base", "a1aa": "ctrl13", "4247": "hq13", "b128": "sol", "f267": "src"}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def inputs():
    raw = (HERE / "inputs.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == "408d2f386089685b334f0418a84b5dbf727e46a55fc510d4fa26e295863c9089", "manifest")
    require(hashlib.sha256((HERE/"PROTOCOL.md").read_bytes()).hexdigest() ==
            "c669fcd8b4419941e793cd880ff7cd85d02fade0fad000664e417a10f03e4777", "protocol")
    data = {}
    for entry in json.loads(raw):
        rev, path = entry["revision"], entry["path"]
        if "U5_INPUTS" in os.environ:
            b = (Path(os.environ["U5_INPUTS"]) / DIRS[rev[:4]] / path).read_bytes()
        else:
            b = subprocess.check_output(["git", "show", rev+":"+path], cwd=HERE.parent)
        require(hashlib.sha256(b).hexdigest() == entry["sha256"], path)
        require(hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest() == entry["blob"], path)
        data[path] = b
    return data


def main():
    data = inputs()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        h = root / "research/hq_reviews/r13"
        for path, b in data.items():
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b)
        logs = []
        for script in ("coupling.py", "es_probe.py", "es_review.py"):
            log = subprocess.check_output([sys.executable, "-I", "-B", str(h/script), str(root)],
                                          cwd=root, timeout=600).replace(b"\r\n", b"\n")
            if script != "es_probe.py":
                require(log == (h/script).with_suffix(".txt").read_bytes(), script)
            logs.append(log)
        output = b"".join(logs)
        require(output == (HERE/"controls.txt").read_bytes(), "combined stdout")
        print("PASS original HQ scripts", hashlib.sha256(output).hexdigest())


if __name__ == "__main__":
    main()
