#!/usr/bin/env python3
"""Independently compare prefix output with a frozen prefix reference in a sandbox."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
NAMES = {"calendar.csv", "archive_fills.csv", "expected_cost.csv"}


def verify_reference(reference, manifest):
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or parts[1] in expected:
            raise ValueError("invalid prefix reference manifest")
        expected[parts[1]] = parts[0]
    if set(expected) != NAMES:
        raise ValueError("prefix reference manifest keys")
    paths = list(reference.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("prefix reference contains a symbolic link")
    actual = {path.relative_to(reference).as_posix() for path in paths if path.is_file()}
    if actual != NAMES:
        raise ValueError("prefix reference file set")
    for name in sorted(NAMES):
        if hashlib.sha256((reference / name).read_bytes()).hexdigest() != expected[name]:
            raise ValueError(f"prefix reference SHA mismatch: {name}")


def execute(prefix_output, prefix_reference, repo, trusted_manifest):
    sandbox = shutil.which("sandbox-exec")
    if sandbox is None:
        print("UNKNOWN sandbox-exec unavailable", file=sys.stderr)
        return 2
    prefix, reference, root = prefix_output.resolve(strict=True), prefix_reference.resolve(strict=True), repo.resolve(strict=True)
    full_output = root / "research/hq_reviews/r22/results/terra_a/first_answer/full/fills.csv"
    full_archive = root / "research/hq_reviews/r20/prefix/archive_fills.csv"
    for probe in (full_output, full_archive):
        if not probe.is_file():
            raise ValueError("full comparison probe is absent")
    if reference == root or root in reference.parents or reference in root.parents:
        raise ValueError("prefix reference must be outside repository")
    verify_reference(reference, trusted_manifest)
    print("PASS prefix reference sha files=3", flush=True)
    with tempfile.TemporaryDirectory(prefix="r22-archive-sandbox-") as temp:
        runtime = Path(temp).resolve() / "runtime"
        runtime.mkdir()
        shutil.copyfile(HERE / "independent_archive.py", runtime / "independent_archive.py")
        denied = [Path("/Users"), Path("/private/tmp"), root]
        allowed = [runtime, prefix, reference]
        rules = ["(version 1)", "(allow default)"]
        rules.extend(f"(deny file-read* (subpath {json.dumps(str(path))}))" for path in denied)
        rules.extend(f"(allow file-read* (subpath {json.dumps(str(path))}))" for path in allowed)
        profile = Path(temp) / "profile.sb"
        profile.write_text("\n".join(rules) + "\n", encoding="utf-8")
        for label, probe in (("full_result", full_output), ("full_archive", full_archive)):
            denied_result = subprocess.run([sandbox, "-f", str(profile), "/bin/cat", str(probe)],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if denied_result.returncode == 0 or "Operation not permitted" not in denied_result.stderr:
                raise ValueError(f"sandbox did not prove denial of {label}")
        print("PASS archive isolation full_archive=DENIED full_result=DENIED", flush=True)
        command = [sandbox, "-f", str(profile), sys.executable, "-I", "-B", str(runtime / "independent_archive.py"),
                   "check", "prefix", str(prefix), str(reference)]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.stdout:
            print(result.stdout, end="", flush=True)
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr, flush=True)
        return result.returncode


def main(argv):
    if len(argv) != 5:
        print("STOP usage: isolate_archive_prefix.py PREFIX_OUTPUT PREFIX_REFERENCE REPO_ROOT TRUSTED_REFERENCE_MANIFEST", file=sys.stderr)
        return 2
    try:
        return execute(*(Path(value) for value in argv[1:]))
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"STOP archive isolation: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
