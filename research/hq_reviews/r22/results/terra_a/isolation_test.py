#!/usr/bin/env python3
"""Reject an isolated synthetic full window mislabeled as prefix."""

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path


SIGNAL_1 = "2019-12-31"
EXECUTION_1 = "2020-01-02"
SIGNAL_2 = "2020-01-31"
EXECUTION_2 = "2020-02-03"
PACKAGE = ("model", "signal", "execution")
TRADE = (*PACKAGE, "security_id")
ORDER = (*TRADE, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
PACKET = (*PACKAGE, "order_count", "orders_sha256")


def write(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def sealed(orders):
    result = []
    for signal, execution in ((SIGNAL_1, EXECUTION_1), (SIGNAL_2, EXECUTION_2)):
        for book in "HBM":
            key = (book, signal, execution)
            group = [row for row in sorted(orders) if row[:3] == key]
            exact = json.dumps([key, group], separators=(",", ":")).encode("ascii")
            result.append((*key, len(group), hashlib.sha256(exact).hexdigest()))
    return result


def exercise(helper, repo):
    print("helper_sha256=" + hashlib.sha256(helper.read_bytes()).hexdigest())
    with tempfile.TemporaryDirectory(prefix="r22-iso-regression-") as temp:
        root = Path(temp)
        inputs = root / "other_copy"
        denied = root / "denied"
        output_area = root / "prefix_out"
        output_area.mkdir()
        out = output_area / "out"
        issues = [f"SYNISO{j:02}" for j in range(30)]
        orders = [("H", SIGNAL_2, EXECUTION_2, issue, "0", "1", "10", "10.50")
                  for issue in issues]
        write(inputs / "calendar.csv", ("date",),
              [(d,) for d in (SIGNAL_1, EXECUTION_1, SIGNAL_2, EXECUTION_2)])
        write(inputs / "orders.csv", ORDER, orders)
        write(inputs / "packets.csv", PACKET, sealed(orders))
        write(denied / "full" / "packets.csv", PACKET, sealed(orders))
        write(inputs / "holdings.csv", ("model", "signal", "security_id", "held_shares", "mark_usd"),
              [("H", SIGNAL_2, issue, "0", "10") for issue in issues])
        market = inputs / "market" / SIGNAL_2
        write(market / "marks.csv", ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd"),
              [(SIGNAL_2, issue, "1", SIGNAL_2 + "T23:00:00+00:00", EXECUTION_2, "10") for issue in issues])
        write(market / "closes.csv", ("date", "security_id", "close_usd", "status"),
              [(EXECUTION_2, issue, "10", "conditional_nominal_vendor_close") for issue in issues])
        invoke = [sys.executable, "-I", "-B", str(helper), str(inputs), str(out), str(denied), str(repo), "14195d2ea72068f95c6942d8dad698f661245ab6122a25d85f680c51e72324e1"]
        process = subprocess.run(invoke, capture_output=True, text=True, timeout=20)
        print(f"helper_exit={process.returncode}")
        if process.stdout:
            print(process.stdout.strip().replace(str(root), "<fixture>"))
        if process.stderr:
            print(process.stderr.strip().replace(str(root), "<fixture>"))
        if (out / "fills.csv").exists():
            with (out / "fills.csv").open(encoding="utf-8", newline="") as handle:
                execution = sorted({row["execution"] for row in csv.DictReader(handle)})
            print("emitted_execution=" + ",".join(execution))
        if process.returncode == 2 and "sandbox-exec unavailable" in process.stderr:
            print("UNKNOWN sandbox-exec unavailable")
            return 2
        if process.returncode == 0 or out.exists():
            print("FAIL full window reached the prefix output")
            return 1
        if "STOP prefix isolation" not in process.stderr or not any(x in process.stderr for x in ("prefix file set mismatch", "prefix SHA mismatch")):
            print("FAIL expected prefix rejection and diagnostic")
            return 1
        print("PASS full window rejected before creating output")
        return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: r22_isolation_v0_test.py ISOLATE_PREFIX_SCRIPT REPO_ROOT")
    sys.exit(exercise(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True)))
