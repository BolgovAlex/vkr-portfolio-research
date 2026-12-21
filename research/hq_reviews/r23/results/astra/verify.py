"""Штатная проверка в чистом клоне без записи в репозиторий"""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
HQ = ROOT.parents[1]


def execute(script, *args, compare=None):
    cmd = [sys.executable, "-I", "-S", "-B", script, *args]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode:
        raise RuntimeError((script.name, p.returncode, p.stdout.decode(), p.stderr.decode()))
    if compare and p.stdout != (ROOT/"checks"/compare).read_bytes():
        raise RuntimeError((script.name, compare))
    print("PASS", script.name, flush=True)


def validate(out):
    manifest = json.loads((ROOT/"manifest.json").read_bytes())
    if (out/"manifest.json").read_bytes() != (ROOT/"manifest.json").read_bytes():
        raise RuntimeError("manifest.json")
    for name, sha in manifest["sha256"].items():
        data = (out/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise RuntimeError(("hash", name))
        if name.startswith("private/"):
            if (ROOT/name).exists():
                raise RuntimeError("private output in repository")
        elif data != (ROOT/name).read_bytes():
            raise RuntimeError(("change", name))
    print("PASS", len(manifest["sha256"]), "hashes including private comparison")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        base = Path(work)
        source, out = base/"input", base/"output"
        execute(HQ/"test_prepare.py")
        execute(HQ/"prepare.py", args.cache or base/"cache", source,
                *([] if args.cache else ["--download"]), compare="prepare.log")
        execute(ROOT/"test_astra.py")
        execute(ROOT/"synthetic_audit.py", ROOT)
        execute(ROOT/"run.py", source, out)
        validate(out)
        execute(ROOT/"audit.py", source, out, compare="audit.json")
        execute(ROOT/"audit_groups.py", ROOT, source, out, compare="groups.json")
        execute(ROOT/"mutations.py", ROOT/"audit.py", source, out, compare="mutations.json")
        execute(ROOT/"guard_tests.py", source, compare="guard.json")
        execute(ROOT/"review.py", source, out, ROOT/"audit.py", compare="review.json")
    print("PASS R23 Astra")


if __name__ == "__main__":
    main()
