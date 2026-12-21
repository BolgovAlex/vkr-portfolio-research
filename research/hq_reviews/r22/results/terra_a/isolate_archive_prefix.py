#!/usr/bin/env python3
"""Compare only pinned prefix output and prefix reference in a sandbox."""

import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path


HERE = Path(__file__).resolve().parent
NAMES = {"calendar.csv", "archive_fills.csv", "expected_cost.csv"}
KEY = ("model", "signal", "execution", "security_id")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
FROZEN_PREFIX = "research/hq_reviews/r22/results/terra_a/first_answer/prefix/"


def manifest(path, trusted_sha):
    if len(trusted_sha) != 64 or any(c not in "0123456789abcdef" for c in trusted_sha):
        raise ValueError("invalid trusted manifest SHA")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != trusted_sha:
        raise ValueError(f"trusted manifest SHA mismatch: {path.name}")
    result = {}
    for line in raw.decode("utf-8").splitlines():
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or parts[1] in result:
            raise ValueError(f"malformed manifest: {path.name}")
        result[parts[1]] = parts[0]
    return result


def table(path, fields):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != list(fields):
            raise ValueError(f"invalid header: {path.name}")
        rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"malformed rows: {path.name}")
    return rows


def verify_reference(reference, trusted):
    if set(trusted) != NAMES:
        raise ValueError("prefix reference manifest keys")
    paths = list(reference.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("prefix reference contains a symbolic link")
    actual = {path.relative_to(reference).as_posix() for path in paths if path.is_file()}
    if actual != NAMES:
        raise ValueError("prefix reference file set")
    for name in sorted(NAMES):
        if hashlib.sha256((reference / name).read_bytes()).hexdigest() != trusted[name]:
            raise ValueError(f"prefix reference SHA mismatch: {name}")
    calendar_rows = table(reference / "calendar.csv", ("date",))
    days = []
    for row in calendar_rows:
        parsed = date.fromisoformat(row["date"])
        if parsed.isoformat() != row["date"]:
            raise ValueError("invalid prefix calendar date")
        days.append(parsed)
    if not days or days != sorted(set(days)) or days[0].isoformat() != "2019-12-31" or days[-1].isoformat() != "2020-01-31":
        raise ValueError("invalid prefix calendar bounds or order")
    keys = []
    for name, fields in (("archive_fills.csv", FILL_FIELDS), ("expected_cost.csv", COST_FIELDS)):
        seen = set()
        for row in table(reference / name, fields):
            key = tuple(row[field] for field in KEY)
            if any(not item for item in key) or key in seen:
                raise ValueError(f"invalid or duplicate prefix reference key: {key}")
            execution = date.fromisoformat(row["execution"])
            if execution.isoformat() != row["execution"] or execution not in days:
                raise ValueError(f"late or invalid prefix reference execution: {key}")
            seen.add(key)
        keys.append(seen)
    if keys[0] != keys[1]:
        raise ValueError("prefix reference fill/cost key mismatch")


def execute(prefix_output, prefix_reference, repo, trusted_reference_manifest, reference_manifest_sha, frozen_manifest_sha, full_root):
    sandbox = shutil.which("sandbox-exec")
    if sandbox is None:
        print("UNKNOWN sandbox-exec unavailable", file=sys.stderr)
        return 2
    prefix, reference, root = prefix_output.resolve(strict=True), prefix_reference.resolve(strict=True), repo.resolve(strict=True)
    hidden = full_root.resolve(strict=True)
    full_output = root / "research/hq_reviews/r22/results/terra_a/first_answer/full/fills.csv"
    full_archive = root / "research/hq_reviews/r20/prefix/archive_fills.csv"
    for probe in (full_output, full_archive):
        if not probe.is_file():
            raise ValueError("full comparison probe is absent")
    full_input_probe = hidden / "full" / "packets.csv"
    full_output_probe = hidden / "out" / "fills.csv"
    if not full_input_probe.is_file() or not full_output_probe.is_file():
        raise ValueError("full workspace probes are absent")
    for allowed in (prefix, reference):
        if allowed == hidden or hidden in allowed.parents or allowed in hidden.parents:
            raise ValueError("prefix paths must be separate from full root")
    if reference == root or root in reference.parents or reference in root.parents:
        raise ValueError("prefix reference must be outside repository")
    reference_hashes = manifest(trusted_reference_manifest, reference_manifest_sha)
    frozen_path = root / "research/hq_reviews/r22/results/terra_a/frozen_sha256.txt"
    frozen_hashes = manifest(frozen_path, frozen_manifest_sha)
    verify_reference(reference, reference_hashes)
    for name in ("fills.csv", "expected_cost.csv"):
        path = prefix / name
        if path.is_symlink() or FROZEN_PREFIX + name not in frozen_hashes:
            raise ValueError(f"untrusted prefix output: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != frozen_hashes[FROZEN_PREFIX + name]:
            raise ValueError(f"prefix output SHA mismatch: {name}")
    print("PASS trusted prefix reference and output SHA", flush=True)
    with tempfile.TemporaryDirectory(prefix="r22-archive-sandbox-") as temp:
        runtime = Path(temp).resolve() / "runtime"
        runtime.mkdir()
        shutil.copyfile(HERE / "independent_archive.py", runtime / "independent_archive.py")
        safe_output, safe_reference = runtime / "prefix_output", runtime / "prefix_reference"
        safe_output.mkdir()
        safe_reference.mkdir()
        for name in ("fills.csv", "expected_cost.csv"):
            shutil.copyfile(prefix / name, safe_output / name)
        for name in sorted(NAMES):
            shutil.copyfile(reference / name, safe_reference / name)
        verify_reference(safe_reference, reference_hashes)
        for name in ("fills.csv", "expected_cost.csv"):
            if hashlib.sha256((safe_output / name).read_bytes()).hexdigest() != frozen_hashes[FROZEN_PREFIX + name]:
                raise ValueError(f"prefix output snapshot SHA mismatch: {name}")
        denied = [Path("/Users"), Path("/private/tmp"), root, hidden]
        rules = ["(version 1)", "(allow default)"]
        rules.extend(f"(deny file-read* (subpath {json.dumps(str(path))}))" for path in denied)
        rules.append(f"(allow file-read* (subpath {json.dumps(str(runtime))}))")
        rules.append(f"(deny file-write* (subpath {json.dumps(str(runtime))}))")
        profile = Path(temp) / "profile.sb"
        profile.write_text("\n".join(rules) + "\n", encoding="utf-8")
        for label, probe in (("full_result", full_output), ("full_archive", full_archive),
                             ("full_workspace_input", full_input_probe), ("full_workspace_output", full_output_probe)):
            denied_result = subprocess.run([sandbox, "-f", str(profile), "/bin/cat", str(probe)],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if denied_result.returncode == 0 or "Operation not permitted" not in denied_result.stderr:
                raise ValueError(f"sandbox did not prove denial of {label}")
        print("PASS archive isolation full_archive=DENIED full_result=DENIED full_workspace=DENIED", flush=True)
        command = [sandbox, "-f", str(profile), sys.executable, "-I", "-B", str(runtime / "independent_archive.py"),
                   "check", "prefix", str(safe_output), str(safe_reference)]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.stdout:
            print(result.stdout, end="", flush=True)
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr, flush=True)
        return result.returncode


def main(argv):
    if len(argv) != 8:
        print("STOP usage: isolate_archive_prefix.py PREFIX_OUTPUT PREFIX_REFERENCE REPO_ROOT TRUSTED_REFERENCE_MANIFEST REFERENCE_MANIFEST_SHA FROZEN_MANIFEST_SHA FULL_ROOT", file=sys.stderr)
        return 2
    try:
        return execute(*(Path(value) for value in argv[1:5]), argv[5], argv[6], Path(argv[7]))
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        print(f"STOP archive isolation: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
