#!/usr/bin/env python3
"""Verify prefix packet commitments with full and source paths denied."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolate_prefix

HERE = Path(__file__).resolve().parent


def execute(input_dir, full_root, repo, trusted_kit_sha):
    sandbox = shutil.which("sandbox-exec")
    if sandbox is None:
        print("UNKNOWN sandbox-exec unavailable", file=sys.stderr)
        return 2
    prefix, hidden, root = input_dir.resolve(strict=True), full_root.resolve(strict=True), repo.resolve(strict=True)
    if prefix == hidden or hidden in prefix.parents or prefix in hidden.parents:
        raise ValueError("prefix must be separate from full root")
    if prefix == root or root in prefix.parents or prefix in root.parents:
        raise ValueError("prefix must be outside the repository")
    probe = hidden / "full" / "packets.csv"
    if not probe.is_file():
        raise ValueError("full input probe is absent")
    count = isolate_prefix.verify_prefix(prefix, root, trusted_kit_sha)
    print(f"PASS prefix trusted kit files={count}", flush=True)
    with tempfile.TemporaryDirectory(prefix="r22-math-sandbox-") as temp:
        runtime = Path(temp).resolve() / "runtime"
        runtime.mkdir()
        for name in ("independent_packets.py", "packets.py"):
            shutil.copyfile(HERE / name, runtime / name)
        shutil.copyfile(root / "research/hq_reviews/r22/kit.csv", runtime / "kit.csv")
        denied = [Path("/Users"), Path("/private/tmp"), root, hidden]
        allowed = [runtime, prefix]
        rules = ["(version 1)", "(allow default)"]
        rules.extend(f"(deny file-read* (subpath {json.dumps(str(path))}))" for path in denied)
        rules.extend(f"(allow file-read* (subpath {json.dumps(str(path))}))" for path in allowed)
        profile = Path(temp) / "profile.sb"
        profile.write_text("\n".join(rules) + "\n", encoding="utf-8")
        denied_result = subprocess.run([sandbox, "-f", str(profile), "/bin/cat", str(probe)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if denied_result.returncode == 0 or "Operation not permitted" not in denied_result.stderr:
            raise ValueError("sandbox did not prove denial of full input")
        print("PASS math isolation full_read=DENIED", flush=True)
        command = [sandbox, "-f", str(profile), sys.executable, "-I", "-B", str(runtime / "independent_packets.py"),
                   "single", "prefix", str(prefix), str(runtime / "kit.csv"), str(runtime / "packets.py")]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.stdout:
            print(result.stdout, end="", flush=True)
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr, flush=True)
        return result.returncode


def main(argv):
    if len(argv) != 5:
        print("STOP usage: isolate_math.py PREFIX_INPUT FULL_ROOT REPO_ROOT TRUSTED_KIT_SHA256", file=sys.stderr)
        return 2
    try:
        return execute(*(Path(value) for value in argv[1:4]), argv[4])
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"STOP math isolation: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
