#!/usr/bin/env python3
"""Run the prefix with the full input and later source trees denied by macOS sandbox."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent


def execute(input_dir, output_dir, full_root, repo):
    sandbox = shutil.which("sandbox-exec")
    if sandbox is None:
        print("UNKNOWN sandbox-exec unavailable", file=sys.stderr)
        return 2
    prefix = input_dir.resolve(strict=True)
    hidden = full_root.resolve(strict=True)
    root = repo.resolve(strict=True)
    if prefix == hidden or hidden in prefix.parents:
        raise ValueError("prefix input is inside the denied full root")
    probe = hidden / "full" / "packets.csv"
    if not probe.is_file():
        raise ValueError("full input probe is absent")
    if output_dir.exists():
        raise ValueError("output directory already exists")
    denied = [hidden, root / "research/hq_reviews/r20", root / "research/hq_reviews/r21"]
    rules = ["(version 1)", "(allow default)"]
    rules.extend(f"(deny file-read* (subpath {json.dumps(str(path))}))" for path in denied)
    with tempfile.TemporaryDirectory(prefix="r22-prefix-sandbox-") as temp:
        profile = Path(temp) / "profile.sb"
        profile.write_text("\n".join(rules) + "\n", encoding="utf-8")
        probe_result = subprocess.run([sandbox, "-f", str(profile), "/bin/cat", str(probe)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if probe_result.returncode == 0 or "Operation not permitted" not in probe_result.stderr:
            raise ValueError("sandbox did not prove denial of full input")
        print("PASS prefix isolation full_read=DENIED", flush=True)
        for program, args in [("run.py", (prefix, output_dir)), ("verify_outputs.py", (prefix, output_dir)),
                              ("independent_money.py", ("check", "prefix", prefix, output_dir))]:
            completed = subprocess.run([sandbox, "-f", str(profile), sys.executable, "-I", "-B",
                                        str(HERE / program), *(str(arg) for arg in args)],
                                       capture_output=True, text=True)
            if completed.stdout:
                print(completed.stdout, end="", flush=True)
            if completed.stderr:
                print(completed.stderr, end="", file=sys.stderr, flush=True)
            if completed.returncode:
                return completed.returncode
    return 0


def main(argv):
    if len(argv) != 5:
        print("STOP usage: isolate_prefix.py PREFIX_INPUT NEW_OUTPUT FULL_ROOT REPO_ROOT", file=sys.stderr)
        return 2
    try:
        return execute(*(Path(value) for value in argv[1:]))
    except (OSError, ValueError) as exc:
        print(f"STOP prefix isolation: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
