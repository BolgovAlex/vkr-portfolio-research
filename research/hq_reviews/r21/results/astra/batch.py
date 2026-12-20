"""Run independent processes in chronological order. Does not read the reference."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c


def batch(inputs, outputs):
    outputs.mkdir()
    log = []
    code = 0
    for key in c.GROUPS:
        group = "_".join(key)
        folder = outputs/group
        proc = subprocess.run([sys.executable, "-I", "-B", str(c.HERE/"run.py"),
                               str(inputs/group), str(folder)], capture_output=True)
        if proc.returncode:
            msg = json.loads(proc.stderr)
            c.require(proc.returncode in (2, 3) and not (folder/"targets.csv").exists(),
                      key, "unhandled module failure")
            code = max(code, proc.returncode)
        else:
            msg = json.loads(proc.stdout)
            c.require(c.digest((folder/"targets.csv").read_bytes()) == msg["targets_sha256"],
                      key, "receipt mismatch")
        log.append(dict(group=group, code=proc.returncode, **msg))
        (outputs/"batch.json").write_bytes(c.encode(log))
    return code


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("outputs", type=Path)
    args = parser.parse_args()
    sys.exit(batch(args.inputs, args.outputs))
