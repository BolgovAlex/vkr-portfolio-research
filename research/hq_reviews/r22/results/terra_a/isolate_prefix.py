#!/usr/bin/env python3
"""Run the pinned prefix with only its inputs and minimal runtime readable."""

import csv
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
RUNTIME_FILES = ("run.py", "packets.py", "r21_core.py", "verify_outputs.py", "independent_money.py")


def verify_prefix(prefix, repo, trusted_kit_sha):
    if len(trusted_kit_sha) != 64 or any(c not in "0123456789abcdef" for c in trusted_kit_sha):
        raise ValueError("invalid trusted kit SHA")
    kit_path = repo / "research/hq_reviews/r22/kit.csv"
    raw = kit_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != trusted_kit_sha:
        raise ValueError("trusted kit SHA mismatch")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    if reader.fieldnames != ["role", "file", "sha256"]:
        raise ValueError("invalid kit header")
    expected = {}
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("malformed kit row")
        if row["role"] == "terra_a" and row["file"].startswith("prefix/"):
            name = row["file"][len("prefix/"):]
            if not name or name in expected or name.startswith("/") or ".." in Path(name).parts:
                raise ValueError("invalid or duplicate prefix kit key")
            expected[name] = row["sha256"]
    if not expected:
        raise ValueError("prefix kit is empty")
    paths = list(prefix.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("prefix contains a symbolic link")
    actual = {p.relative_to(prefix).as_posix() for p in paths if p.is_file()}
    if actual != set(expected):
        raise ValueError(f"prefix file set mismatch: {sorted(actual ^ set(expected))[:1]}")
    for name, sha in expected.items():
        if hashlib.sha256((prefix / name).read_bytes()).hexdigest() != sha:
            raise ValueError(f"prefix SHA mismatch: {name}")
    return len(expected)


def execute(input_dir, output_dir, full_root, repo, trusted_kit_sha):
    sandbox = shutil.which("sandbox-exec")
    if sandbox is None:
        print("UNKNOWN sandbox-exec unavailable", file=sys.stderr)
        return 2
    prefix = input_dir.resolve(strict=True)
    hidden = full_root.resolve(strict=True)
    root = repo.resolve(strict=True)
    out_parent = output_dir.parent.resolve(strict=True)
    for allowed in (prefix, out_parent):
        if allowed == hidden or hidden in allowed.parents or allowed in hidden.parents:
            raise ValueError("prefix and output paths must be separate from full root")
        if allowed == root or root in allowed.parents or allowed in root.parents:
            raise ValueError("prefix and output paths must be outside the repository")
    if output_dir.exists():
        raise ValueError("output directory already exists")
    if any(out_parent.iterdir()):
        raise ValueError("output parent must be empty")
    probe = hidden / "full" / "packets.csv"
    if not probe.is_file():
        raise ValueError("full input probe is absent")
    count = verify_prefix(prefix, root, trusted_kit_sha)
    print(f"PASS prefix trusted kit files={count}", flush=True)
    with tempfile.TemporaryDirectory(prefix="r22-prefix-sandbox-") as temp:
        temp_path = Path(temp).resolve()
        runtime = temp_path / "runtime"
        runtime.mkdir()
        for name in RUNTIME_FILES:
            shutil.copyfile(HERE / name, runtime / name)
        denied = [Path("/Users"), Path("/private/tmp"), root, hidden]
        allowed = [runtime, prefix, out_parent]
        rules = ["(version 1)", "(allow default)"]
        rules.extend(f"(deny file-read* (subpath {json.dumps(str(path))}))" for path in denied)
        rules.extend(f"(allow file-read* (subpath {json.dumps(str(path))}))" for path in allowed)
        profile = temp_path / "profile.sb"
        profile.write_text("\n".join(rules) + "\n", encoding="utf-8")
        probes = [("full", probe), ("repo", root / "research/hq_reviews/r20/prefix/archive_orders.csv")]
        for label, probe_path in probes:
            if not probe_path.is_file():
                raise ValueError(f"{label} denial probe is absent")
            denied_result = subprocess.run([sandbox, "-f", str(profile), "/bin/cat", str(probe_path)],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if denied_result.returncode == 0 or "Operation not permitted" not in denied_result.stderr:
                raise ValueError(f"sandbox did not prove denial of {label}")
        print("PASS prefix isolation full_read=DENIED repo_read=DENIED", flush=True)
        commands = [("run.py", (prefix, output_dir)), ("verify_outputs.py", (prefix, output_dir)),
                    ("independent_money.py", ("check", "prefix", prefix, output_dir))]
        for program, args in commands:
            completed = subprocess.run([sandbox, "-f", str(profile), sys.executable, "-I", "-B",
                                        str(runtime / program), *(str(arg) for arg in args)],
                                       capture_output=True, text=True)
            if completed.stdout:
                print(completed.stdout, end="", flush=True)
            if completed.stderr:
                print(completed.stderr, end="", file=sys.stderr, flush=True)
            if completed.returncode:
                return completed.returncode
    return 0


def main(argv):
    if len(argv) != 6:
        print("STOP usage: isolate_prefix.py PREFIX_INPUT NEW_OUTPUT FULL_ROOT REPO_ROOT TRUSTED_KIT_SHA256", file=sys.stderr)
        return 2
    try:
        return execute(*(Path(value) for value in argv[1:5]), argv[5])
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        print(f"STOP prefix isolation: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
