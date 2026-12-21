#!/usr/bin/env python3
"""Check that prefix archive isolation rejects a jointly replaced reference and manifest."""

import csv
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
SIGNAL_1, EXECUTION_1 = "2019-12-31", "2020-01-02"
SIGNAL_2, EXECUTION_2 = "2020-01-31", "2020-02-03"
ROLE = Path("research/hq_reviews/r22/results/terra_a")


def write(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def invoke(helper, output, reference, repo, manifest, trailing):
    command = [sys.executable, "-I", "-B", str(helper), str(output), str(reference), str(repo),
               str(manifest), *trailing]
    return subprocess.run(command, capture_output=True, text=True, timeout=20)


def run(helper, repo, trailing):
    print("isolate_archive_prefix_sha256=" + sha(helper))
    failures = 0
    with tempfile.TemporaryDirectory(prefix="r22-archive-isolation-regression-") as temp:
        root = Path(temp)
        reference, output = root / "reference", root / "output"
        hidden = root / "full_root"
        (hidden / "full").mkdir(parents=True)
        (hidden / "out").mkdir()
        (hidden / "full" / "packets.csv").write_text("synthetic\n", encoding="utf-8")
        (hidden / "out" / "fills.csv").write_text("synthetic\n", encoding="utf-8")
        reference.mkdir()
        output.mkdir()
        prefix = [("H", SIGNAL_1, EXECUTION_1, f"SYNARP{i:02}") for i in range(30)]
        late = ("M", SIGNAL_2, EXECUTION_2, "SYNAR.LATE")
        write(reference / "calendar.csv", ("date",),
              [(d,) for d in (SIGNAL_1, EXECUTION_1, SIGNAL_2, EXECUTION_2)])
        write(reference / "archive_fills.csv", FILL_FIELDS, [(*k, 10, 10) for k in [*prefix, late]])
        write(reference / "expected_cost.csv", COST_FIELDS, [(*k, "0.03") for k in [*prefix, late]])
        write(output / "fills.csv", FILL_FIELDS, [(*k, 10, 10) for k in prefix])
        write(output / "expected_cost.csv", COST_FIELDS, [(*k, "0.03") for k in prefix])
        manifest = root / "substituted.txt"
        manifest.write_text("".join(f"{sha(p)}  {p.name}\n" for p in sorted(reference.iterdir())),
                            encoding="utf-8")
        cases = (("jointly_substituted_reference_and_manifest", manifest, trailing),
                 ("substituted_reference_with_frozen_manifest", repo / ROLE / "prefix_reference_sha256.txt", trailing),
                 ("missing_manifest", root / "missing.txt", trailing),
                 ("late_reference_with_new_manifest_sha", manifest, [sha(manifest), trailing[1]]))
        for name, file, suffix in cases:
            process = invoke(helper, output, reference, repo, file, [*suffix, str(hidden)])
            log = (process.stdout + process.stderr).strip().replace(str(root), "<fixture>")
            good = (process.returncode == 1 and "STOP archive isolation:" in log
                    and "PASS independent archive prefix" not in log)
            if name == "late_reference_with_new_manifest_sha":
                good = good and "invalid prefix calendar bounds or order" in log
            failures += not good
            print(f"{name} {'PASS' if good else 'FAIL'} exit={process.returncode}")
            print(log)
    print(f"FAILURES={failures}")
    return bool(failures)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: r22_archive_isolation_v0_test.py ISOLATE_ARCHIVE_PREFIX REPO_ROOT [HELPER_SUFFIX ...]")
    sys.exit(run(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), sys.argv[3:]))
