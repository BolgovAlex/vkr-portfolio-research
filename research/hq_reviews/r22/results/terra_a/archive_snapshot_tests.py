#!/usr/bin/env python3
"""Check that archive isolation rejects mutations during copy and denies sandbox writes."""

import contextlib
import hashlib
import importlib.util
import io
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch


ROLE = Path("research/hq_reviews/r22/results/terra_a")
REFERENCE_MANIFEST_SHA = "22cad3770c96987b476e1e29654294116ebdce3b6db244bd3fc7965c3078f81e"
FROZEN_MANIFEST_SHA = "2e1cbd3c6aeb05fc912895b9c9e924698a64b7a1a0044bede19b42ae574fe68d"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(helper):
    spec = importlib.util.spec_from_file_location("r22_snapshot_helper", helper)
    require(spec is not None and spec.loader is not None, "snapshot helper loader unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mutation(module, run, prefix, reference, label):
    copy = shutil.copyfile
    with tempfile.TemporaryDirectory(prefix="r22-check-then-copy-test-") as temp:
        root = Path(temp).resolve()
        prefix_copy, reference_copy = root / "prefix", root / "reference"
        shutil.copytree(prefix, prefix_copy)
        shutil.copytree(reference, reference_copy)
        changed = (prefix_copy if label == "output" else reference_copy) / "expected_cost.csv"
        expected = ("prefix output snapshot SHA mismatch" if label == "output"
                    else "prefix reference SHA mismatch") + ": expected_cost.csv"
        changes = []

        def mutate_before_copy(src, dst, *args, **kwargs):
            if Path(src).resolve() == changed:
                with changed.open("ab") as stream:
                    stream.write(b"\n")
                changes.append(changed.name)
            return copy(src, dst, *args, **kwargs)

        with patch.object(module.shutil, "copyfile", mutate_before_copy), \
             patch.object(module.subprocess, "run", side_effect=ValueError("sandbox launched with changed bytes")) as call, \
             contextlib.redirect_stdout(io.StringIO()):
            try:
                run(prefix_copy, reference_copy)
            except ValueError as exc:
                require(str(exc) == expected, f"unexpected {label} diagnostic: {exc}")
                require(changes == ["expected_cost.csv"] and not call.called, f"{label} copy not isolated")
            else:
                raise ValueError(f"{label} mutation accepted")
    print(f"PASS {label} mutation between validation and copy: {expected}")


def runtime_is_read_only(module, run, prefix, reference):
    subprocess_run = subprocess.run
    checked = []

    def probe_write(command, *args, **kwargs):
        if not checked:
            sandbox, _, profile = command[:3]
            marker = Path(profile).parent / "runtime" / "snapshot_write_probe"
            result = subprocess_run([sandbox, "-f", profile, "/bin/sh", "-c",
                                     'printf marker > "$1"', "sh", str(marker)],
                                    capture_output=True, text=True, timeout=15)
            require(result.returncode != 0 and not marker.exists() and "Operation not permitted" in result.stderr,
                    "sandbox runtime write was not denied")
            checked.append(True)
        return subprocess_run(command, *args, **kwargs)

    with patch.object(module.subprocess, "run", probe_write):
        require(run(prefix, reference) == 0 and checked, "sandbox did not complete nominal comparison")
    print("PASS sandbox write to runtime denied")


def main(argv):
    require(len(argv) == 4, "usage: r22_archive_snapshot_tests.py ISOLATE_ARCHIVE_PREFIX REPO_ROOT PREPARED_REFERENCE")
    helper, repo, reference = (Path(arg).resolve(strict=True) for arg in argv[1:])
    module = load(helper)
    print("isolate_archive_prefix_sha256=" + hashlib.sha256(helper.read_bytes()).hexdigest())
    prefix, manifest = repo / ROLE / "first_answer/prefix", repo / ROLE / "prefix_reference_sha256.txt"
    hidden_temp = tempfile.TemporaryDirectory(prefix="r22-snapshot-hidden-")
    hidden = Path(hidden_temp.name)
    (hidden / "full").mkdir()
    (hidden / "out").mkdir()
    (hidden / "full" / "packets.csv").write_text("synthetic\n", encoding="utf-8")
    (hidden / "out" / "fills.csv").write_text("synthetic\n", encoding="utf-8")

    def run(output, frozen_reference):
        return module.execute(output, frozen_reference, repo, manifest, REFERENCE_MANIFEST_SHA, FROZEN_MANIFEST_SHA, hidden)

    for label in ("output", "reference"):
        mutation(module, run, prefix, reference, label)
    runtime_is_read_only(module, run, prefix, reference)
    hidden_temp.cleanup()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"FAIL snapshot tests: {exc}")
