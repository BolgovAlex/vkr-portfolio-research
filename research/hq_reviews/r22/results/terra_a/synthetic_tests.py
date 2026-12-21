#!/usr/bin/env python3
"""Black-box R22 Terra A probes on artificial submissions only."""

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path


HERE = Path(__file__).resolve().parent
RUN = HERE / "run.py"
VERIFY_OUTPUTS = HERE / "verify_outputs.py"
VERIFY_MANIFEST = HERE / "verify_manifest.py"
KEY = ("model", "signal", "execution", "security_id")
PACKAGE = KEY[:3]
ORDERS = KEY + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
PACKETS = PACKAGE + ("order_count", "orders_sha256")
HOLDINGS = ("model", "signal", "security_id", "held_shares", "mark_usd")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
CLOSES = ("date", "security_id", "close_usd", "status")
FILLS = KEY + ("archived_fill", "fill_price_usd")
COSTS = KEY + ("commission_usd",)
SIGNAL_1 = "2019-12-31"
SIGNAL_2 = "2020-01-31"
EXEC_1 = "2020-01-02"
EXEC_2 = "2020-02-03"
STAT = "conditional_nominal_vendor_close"
FAILURES = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def table(path, fields):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        require(reader.fieldnames == list(fields), f"{path.name}: header {reader.fieldnames}")
        rows = list(reader)
    require(all(None not in row and all(v is not None for v in row.values()) for row in rows),
            f"{path.name}: malformed row")
    return rows


def write(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def key(row, fields=KEY):
    return tuple(str(row[name]) for name in fields)


def order(model, signal, execution, security, held, quantity, mark, limit):
    return dict(model=model, signal=signal, execution=execution, security_id=security,
                held_at_signal=str(held), signed_order=str(quantity),
                signal_mark_usd=str(mark), order_limit_usd=str(limit))


def make_orders():
    return [
        order("H", SIGNAL_1, EXEC_1, "SYN.A", 0, 3, "10.01", "10.51"),
        order("H", SIGNAL_1, EXEC_1, "SYN.B", 9, -6, "10.01", "9.51"),
        order("B", SIGNAL_1, EXEC_1, "SYN.C", 0, 4, "10.01", "10.51"),
        order("H", SIGNAL_2, EXEC_2, "SYN.D", 3, -2, "10.01", "9.51"),
        order("B", SIGNAL_2, EXEC_2, "SYN.E", 2, -1, "10.01", "9.51"),
        order("M", SIGNAL_2, EXEC_2, "SYN.F", 0, 1, "20.00", "21.00"),
    ]


def make_market(signal):
    if signal == SIGNAL_1:
        quotes = [("SYN.A", "1", "10.01", "10.51"),
                  ("SYN.B", "1", "10.01", "9.51"),
                  ("SYN.C", "1", "10.01", "10.52")]
        execution = EXEC_1
    else:
        quotes = [("SYN.D", "1", "10.01", "9.50"),
                  ("SYN.E", "0", "10.01", "9.51"),
                  ("SYN.F", "1", "20.00", "21.00")]
        execution = EXEC_2
    marks = [dict(signal=signal, security_id=security, active=active,
                  signal_at_utc=signal + "T23:00:00+00:00", next_session=execution,
                  mark_usd=mark) for security, active, mark, _ in quotes]
    closes = [dict(date=execution, security_id=security, close_usd=price, status=STAT)
              for security, _, _, price in quotes]
    return marks, closes


def expected_packages(prefix):
    periods = [(SIGNAL_1, EXEC_1)] if prefix else [(SIGNAL_1, EXEC_1), (SIGNAL_2, EXEC_2)]
    return [(book, signal, execution) for signal, execution in periods for book in ("H", "B", "M")]


def seal(packages, orders):
    """Independent sender creates the fixed package commitments before outcomes."""
    result = []
    for packet in sorted(packages):
        entries = [tuple(row[field] for field in ORDERS)
                   for row in sorted(orders, key=lambda row: key(row))
                   if key(row, PACKAGE) == packet]
        raw = json.dumps([packet, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        result.append(dict(zip(PACKAGE, packet), order_count=str(len(entries)),
                           orders_sha256=hashlib.sha256(raw).hexdigest()))
    return result


def packet_manifest(root, input_dir):
    packet = input_dir / "packets.csv"
    digest = hashlib.sha256(packet.read_bytes()).hexdigest()
    trusted = root / "trusted" / "sender_manifest.csv"
    write(trusted, ("role", "file", "sha256"),
          [dict(role="synthetic", file="case/packets.csv", sha256=digest)])
    return trusted


def fixture(root, prefix=False, transform=None, reverse=False):
    input_dir = root / "input"
    input_dir.mkdir(parents=True)
    dates = [SIGNAL_1, EXEC_1, SIGNAL_2] + ([] if prefix else [EXEC_2])
    orders = [row for row in make_orders() if not prefix or row["signal"] == SIGNAL_1]
    holdings = [dict(model=row["model"], signal=row["signal"], security_id=row["security_id"],
                     held_shares=row["held_at_signal"], mark_usd=row["signal_mark_usd"])
                for row in orders]
    markets = {signal: make_market(signal) for signal in ([SIGNAL_1] if prefix else [SIGNAL_1, SIGNAL_2])}
    packages = expected_packages(prefix)
    data = dict(dates=dates, orders=orders, holdings=holdings, markets=markets, packages=packages)
    if transform is not None:
        transform(data)
    rows = seal(data["packages"], data["orders"])
    if reverse:
        data["orders"].reverse()
        data["holdings"].reverse()
        rows.reverse()
        for marks, closes in data["markets"].values():
            marks.reverse()
            closes.reverse()
    write(input_dir / "calendar.csv", ("date",), [dict(date=day) for day in data["dates"]])
    write(input_dir / "orders.csv", ORDERS, data["orders"])
    write(input_dir / "packets.csv", PACKETS, rows)
    write(input_dir / "holdings.csv", HOLDINGS, data["holdings"])
    for signal, (marks, closes) in data["markets"].items():
        market = input_dir / "market" / signal
        write(market / "marks.csv", MARKS, marks)
        write(market / "closes.csv", CLOSES, closes)
    trusted = packet_manifest(root, input_dir)
    return input_dir, trusted


def call(script, *args):
    return subprocess.run([sys.executable, "-I", "-B", str(script), *(str(arg) for arg in args)],
                          capture_output=True, text=True, timeout=20)


def trusted_check(input_dir, trusted):
    return call(VERIFY_MANIFEST, input_dir / "packets.csv", trusted, "synthetic", "case/packets.csv")


def text_files(output):
    if not output.exists():
        return ""
    text = []
    for path in output.rglob("*"):
        if path.is_file() and path.suffix in (".csv", ".json", ".txt", ".log"):
            text.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(text)


def diagnostic(process, output):
    return process.stdout + "\n" + process.stderr + "\n" + text_files(output)


def keyed(rows):
    result = {}
    for row in rows:
        k = key(row)
        require(k not in result, f"duplicate key in output {k}")
        result[k] = row
    return result


def expected_results(prefix=False):
    answer = {}
    for row in make_orders():
        if prefix and row["signal"] != SIGNAL_1:
            continue
        instrument = row["security_id"]
        amount = int(row["signed_order"])
        if instrument in ("SYN.C", "SYN.D"):
            answer[key(row)] = (0, None, Fraction(0))
        else:
            price = Fraction("21.00" if instrument == "SYN.F" else
                             "10.51" if instrument == "SYN.A" else "9.51")
            answer[key(row)] = (amount, price, Fraction(3, 10000) * abs(amount) * price)
    return answer


def accepted(output, prefix=False):
    fills = keyed(table(output / "fills.csv", FILLS))
    costs = keyed(table(output / "expected_cost.csv", COSTS))
    expected = expected_results(prefix)
    require(fills.keys() == costs.keys() == expected.keys(), "wrong result keys")
    for k, (quantity, price, fee) in expected.items():
        item = fills[k]
        require(Fraction(item["archived_fill"]) == quantity, f"wrong quantity {k}")
        actual_price = Fraction(item["fill_price_usd"]) if item["fill_price_usd"] else None
        require(actual_price == price, f"wrong price {k}")
        require(Fraction(costs[k]["commission_usd"]) == fee, f"wrong commission {k}")
    return fills, costs


def package_status(output, packet):
    path = output / "packet_diagnostics.csv"
    require(path.is_file(), "missing packet_diagnostics.csv")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle, strict=True)
        require(all(name in reader.fieldnames for name in PACKAGE + ("status",)), "packet diagnostics header")
        rows = [row for row in reader if key(row, PACKAGE) == packet]
    require(len(rows) == 1, f"packet diagnostics missing/duplicated {packet}")
    return rows[0]["status"]


def expect_success(input_dir, output, trusted, prefix=False):
    proof = trusted_check(input_dir, trusted)
    require(proof.returncode == 0, f"trusted manifest refused: {proof.stdout}{proof.stderr}")
    result = call(RUN, input_dir, output)
    require(result.returncode == 0, f"unexpected run failure {result.returncode}: {diagnostic(result, output)}")
    fills, costs = accepted(output, prefix)
    check = call(VERIFY_OUTPUTS, input_dir, output)
    require(check.returncode == 0, f"output verification failed: {check.stdout}{check.stderr}")
    status = package_status(output, ("M", SIGNAL_1, EXEC_1))
    require(status == "PASS", f"zero packet status {status}")
    return fills, costs


def expect_failure(process, output, status=None, key_parts=()):
    report = diagnostic(process, output)
    require(process.returncode != 0, f"invalid input accepted: {report}")
    require("STOP" in report or "UNKNOWN" in report, f"no STOP/UNKNOWN: {report}")
    if status:
        require(status in report, f"missing {status}: {report}")
    for part in key_parts:
        require(str(part) in report, f"missing key {part}: {report}")
    require(not (output / "fills.csv").exists() and not (output / "expected_cost.csv").exists(),
            "incomplete package exposed as accepted top-level pair")


def expect_partial(output, absent, present):
    partial = output / "partial"
    fills = keyed(table(partial / "fills.csv", FILLS))
    costs = keyed(table(partial / "expected_cost.csv", COSTS))
    require(fills.keys() == costs.keys(), "partial fills and cost differ")
    require(set(absent).isdisjoint(fills), f"incomplete package leaked {absent}")
    require(set(present).issubset(fills), f"independent packet lost {present}")


def rewrite(path, fields, rows):
    write(path, fields, rows)


def run_test(name, action):
    try:
        with tempfile.TemporaryDirectory(prefix="r22_terra_a_synthetic_") as root:
            action(Path(root))
    except Exception as exc:
        FAILURES.append(name)
        print(f"{name}: FAIL: {exc}", flush=True)
    else:
        print(f"{name}: PASS", flush=True)


def baseline(root, prefix=False, reverse=False, transform=None):
    inputs, trusted = fixture(root, prefix=prefix, reverse=reverse, transform=transform)
    output = root / "output"
    expect_success(inputs, output, trusted, prefix=prefix)
    return inputs, trusted, output


def case_baseline(root):
    baseline(root)


def case_prefix(root):
    inputs, _, output = baseline(root, prefix=True)
    require(not (inputs.parent / "full").exists(), "full input present in prefix fixture")
    require(not (inputs / "market" / SIGNAL_2).exists(), "future market present in prefix input")
    require(len(table(output / "fills.csv", FILLS)) == 3, "prefix count")


def case_reorder(root):
    baseline(root, reverse=True)


def case_decoy(root):
    inputs, trusted = fixture(root)
    (inputs / "archive_fills.csv").write_text("synthetic,unusable,decoy\nNOT,AN,ORACLE\n", encoding="utf-8")
    (inputs / "expected_cost.csv").write_text("synthetic,unusable,decoy\nNOT,AN,ORACLE\n", encoding="utf-8")
    expect_success(inputs, root / "output", trusted)


def case_invalid_market(root, field, value, expected_status):
    inputs, trusted = fixture(root)
    market = inputs / "market" / SIGNAL_1 / ("marks.csv" if field == "active" else "closes.csv")
    fields = MARKS if field == "active" else CLOSES
    rows = table(market, fields)
    for row in rows:
        if row["security_id"] == "SYN.A":
            row[field] = value
    rewrite(market, fields, rows)
    require(trusted_check(inputs, trusted).returncode == 0, "packet manifest altered")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, expected_status, ("H", SIGNAL_1, EXEC_1, "SYN.A"))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("H", SIGNAL_2, EXEC_2, "SYN.D")])


def case_missing_close(root):
    inputs, trusted = fixture(root)
    path = inputs / "market" / SIGNAL_1 / "closes.csv"
    rows = [row for row in table(path, CLOSES) if row["security_id"] != "SYN.A"]
    rewrite(path, CLOSES, rows)
    require(trusted_check(inputs, trusted).returncode == 0, "packet manifest altered")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "UNKNOWN", ("H", SIGNAL_1, EXEC_1, "SYN.A"))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("H", SIGNAL_2, EXEC_2, "SYN.D")])


def case_changed_holdings(root, missing=False, duplicate=False):
    inputs, trusted = fixture(root)
    path = inputs / "holdings.csv"
    rows = table(path, HOLDINGS)
    target = next(row for row in rows if row["security_id"] == "SYN.A")
    if missing:
        rows.remove(target)
    elif duplicate:
        rows.append(dict(target))
    else:
        target["held_shares"] = "1"
    rewrite(path, HOLDINGS, rows)
    require(trusted_check(inputs, trusted).returncode == 0, "packet manifest altered")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "UNKNOWN" if missing else "STOP", ("H", SIGNAL_1, EXEC_1, "SYN.A"))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("B", SIGNAL_2, EXEC_2, "SYN.E")])


def case_invalid_sale(root):
    def alter(data):
        target = next(row for row in data["orders"] if row["security_id"] == "SYN.B")
        target["signed_order"] = "-10"
    inputs, trusted = fixture(root, transform=alter)
    require(trusted_check(inputs, trusted).returncode == 0, "synthetic trusted manifest failed")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1, "SYN.B"))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])


def case_duplicate(root, kind):
    inputs, trusted = fixture(root)
    path = inputs / ("orders.csv" if kind == "orders" else "packets.csv")
    fields = ORDERS if kind == "orders" else PACKETS
    rows = table(path, fields)
    target = next(row for row in rows if row["model"] == "H" and row["signal"] == SIGNAL_1)
    rows.append(dict(target))
    rewrite(path, fields, rows)
    proof = trusted_check(inputs, trusted)
    require((proof.returncode == 0) == (kind == "orders"), "wrong manifest result")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("B", SIGNAL_2, EXEC_2, "SYN.E")])


def case_lost_packet(root, empty=False, remove_orders=False):
    inputs, trusted = fixture(root)
    packet_path = inputs / "packets.csv"
    packet_rows = table(packet_path, PACKETS)
    book = "M" if empty else "H"
    packet_rows = [row for row in packet_rows if not (row["model"] == book and row["signal"] == SIGNAL_1)]
    rewrite(packet_path, PACKETS, packet_rows)
    if remove_orders:
        path = inputs / "orders.csv"
        orders = [row for row in table(path, ORDERS) if not (row["model"] == book and row["signal"] == SIGNAL_1)]
        rewrite(path, ORDERS, orders)
    require(trusted_check(inputs, trusted).returncode != 0, "removed packet matched trusted manifest")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, None, (book, SIGNAL_1, EXEC_1))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")] if book == "H" else [],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])


def case_same_key_order_tamper(root):
    inputs, trusted = fixture(root)
    path = inputs / "orders.csv"
    rows = table(path, ORDERS)
    next(row for row in rows if row["security_id"] == "SYN.A")["signed_order"] = "4"
    rewrite(path, ORDERS, rows)
    require(trusted_check(inputs, trusted).returncode == 0, "trusted packet changed")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("H", SIGNAL_2, EXEC_2, "SYN.D")])


def case_order_held_mismatch(root):
    def alter(data):
        target = next(row for row in data["orders"] if row["security_id"] == "SYN.A")
        target["held_at_signal"] = "1"
    inputs, trusted = fixture(root, transform=alter)
    require(trusted_check(inputs, trusted).returncode == 0, "synthetic trusted manifest failed")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1, "SYN.A"))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])


def case_order_held_commitment_tamper(root):
    inputs, trusted = fixture(root)
    path = inputs / "orders.csv"
    rows = table(path, ORDERS)
    next(row for row in rows if row["security_id"] == "SYN.A")["held_at_signal"] = "1"
    rewrite(path, ORDERS, rows)
    require(trusted_check(inputs, trusted).returncode == 0, "trusted packet changed")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])


def case_refusal_fee_tamper(root):
    inputs, _, output = baseline(root)
    path = output / "expected_cost.csv"
    rows = table(path, COSTS)
    next(row for row in rows if row["security_id"] == "SYN.C")["commission_usd"] = "1/1000000"
    rewrite(path, COSTS, rows)
    process = call(VERIFY_OUTPUTS, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report, f"nonzero refusal commission accepted: {report}")
    for part in ("B", SIGNAL_1, EXEC_1, "SYN.C"):
        require(part in report, f"missing affected key {part}: {report}")


def case_fill_quantity_tamper(root, false_refusal):
    inputs, _, output = baseline(root)
    fills_path = output / "fills.csv"
    costs_path = output / "expected_cost.csv"
    fills = table(fills_path, FILLS)
    costs = table(costs_path, COSTS)
    amount = 0 if false_refusal else 2
    price = Fraction("10.51")
    row = next(item for item in fills if item["security_id"] == "SYN.A")
    row["archived_fill"] = str(amount)
    row["fill_price_usd"] = "" if false_refusal else str(price)
    next(item for item in costs if item["security_id"] == "SYN.A")["commission_usd"] = str(Fraction(3, 10000) * amount * price)
    rewrite(fills_path, FILLS, fills)
    rewrite(costs_path, COSTS, costs)
    process = call(VERIFY_OUTPUTS, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report, f"changed execution quantity accepted: {report}")
    for part in ("H", SIGNAL_1, EXEC_1, "SYN.A"):
        require(part in report, f"missing affected key {part}: {report}")

def case_fill_price_tamper(root, outside):
    inputs, _, output = baseline(root)
    fills_path = output / "fills.csv"
    costs_path = output / "expected_cost.csv"
    fills = table(fills_path, FILLS)
    costs = table(costs_path, COSTS)
    security = "SYN.C" if outside else "SYN.A"
    amount = 4 if outside else 3
    price = Fraction("10.52" if outside else "10.50")
    row = next(item for item in fills if item["security_id"] == security)
    row["archived_fill"] = str(amount)
    row["fill_price_usd"] = str(price)
    next(item for item in costs if item["security_id"] == security)["commission_usd"] = str(Fraction(3, 10000) * amount * price)
    rewrite(fills_path, FILLS, fills)
    rewrite(costs_path, COSTS, costs)
    process = call(VERIFY_OUTPUTS, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report, f"changed execution price accepted: {report}")
    for part in (("B" if outside else "H"), SIGNAL_1, EXEC_1, security):
        require(part in report, f"missing affected key {part}: {report}")

def case_joint_order_and_manifest_tamper(root):
    inputs, trusted = fixture(root)
    order_path = inputs / "orders.csv"
    orders = table(order_path, ORDERS)
    next(row for row in orders if row["security_id"] == "SYN.A")["signed_order"] = "4"
    rewrite(order_path, ORDERS, orders)
    rewrite(inputs / "packets.csv", PACKETS, seal(expected_packages(False), orders))
    proof = trusted_check(inputs, trusted)
    require(proof.returncode != 0 and "STOP" in (proof.stdout + proof.stderr),
            "independent manifest failed to catch joint substitution")


def case_output_tamper(root, kind):
    inputs, _, output = baseline(root)
    fills_path = output / "fills.csv"
    cost_path = output / "expected_cost.csv"
    fills = table(fills_path, FILLS)
    costs = table(cost_path, COSTS)
    if kind == "joint_delete":
        fills = [row for row in fills if row["security_id"] != "SYN.A"]
        costs = [row for row in costs if row["security_id"] != "SYN.A"]
        rewrite(fills_path, FILLS, fills)
        rewrite(cost_path, COSTS, costs)
    else:
        target = next(row for row in costs if row["security_id"] == "SYN.A")
        target["commission_usd"] = str(Fraction(target["commission_usd"]) + Fraction(1, 1000000))
        rewrite(cost_path, COSTS, costs)
    process = call(VERIFY_OUTPUTS, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report, f"output tamper accepted: {report}")
    for part in ("H", SIGNAL_1, EXEC_1, "SYN.A"):
        require(part in report, f"missing affected key {part}: {report}")


def case_later_market_independence(root):
    inputs, trusted = fixture(root)
    early = inputs / "market" / SIGNAL_1
    marks_path = early / "marks.csv"
    marks = table(marks_path, MARKS)
    marks.append(dict(signal=SIGNAL_2, security_id="SYN.A", active="1",
                      signal_at_utc=SIGNAL_2 + "T23:00:00+00:00", next_session=EXEC_2,
                      mark_usd="999.00"))
    rewrite(marks_path, MARKS, marks)
    close_path = early / "closes.csv"
    closes = table(close_path, CLOSES)
    closes.append(dict(date="2020-01-03", security_id="SYN.A", close_usd="999.00", status=STAT))
    rewrite(close_path, CLOSES, closes)
    expect_success(inputs, root / "output", trusted)


def case_commitment_before_close(root):
    inputs, trusted = fixture(root)
    order_path = inputs / "orders.csv"
    rows = table(order_path, ORDERS)
    next(row for row in rows if row["security_id"] == "SYN.A")["signed_order"] = "4"
    rewrite(order_path, ORDERS, rows)
    (inputs / "market" / SIGNAL_1 / "closes.csv").unlink()
    require(trusted_check(inputs, trusted).returncode == 0, "trusted packet changed")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1))
    path = output / "packet_diagnostics.csv"
    with path.open(newline="", encoding="utf-8") as handle:
        report = list(csv.DictReader(handle, strict=True))
    row = next(item for item in report if key(item, PACKAGE) == ("H", SIGNAL_1, EXEC_1))
    require(row["status"] == "STOP" and any(word in row["reason"].lower() for word in ("commit", "order", "sha", "hash")),
            f"price was considered before order commitment: {row}")
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("H", SIGNAL_2, EXEC_2, "SYN.D"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])


def case_malformed_order_keyed(root):
    inputs, trusted = fixture(root)
    path = inputs / "orders.csv"
    rows = table(path, ORDERS)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(ORDERS)
        for row in rows:
            values = [row[field] for field in ORDERS]
            writer.writerow(values[:-1] if row["security_id"] == "SYN.A" else values)
    require(trusted_check(inputs, trusted).returncode == 0, "trusted packet changed")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])

def case_malformed_packet_keyed(root, missing):
    inputs, trusted = fixture(root)
    path = inputs / "packets.csv"
    rows = table(path, PACKETS)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(PACKETS)
        for row in rows:
            values = [row[field] for field in PACKETS]
            if key(row, PACKAGE) == ("H", SIGNAL_1, EXEC_1):
                values = values[:-1] if missing else values + ["extra"]
            writer.writerow(values)
    require(trusted_check(inputs, trusted).returncode != 0, "altered packet matched trusted manifest")
    output = root / "output"
    process = call(RUN, inputs, output)
    expect_failure(process, output, "STOP", ("H", SIGNAL_1, EXEC_1))
    expect_partial(output,
                   [("H", SIGNAL_1, EXEC_1, "SYN.A"), ("H", SIGNAL_1, EXEC_1, "SYN.B")],
                   [("B", SIGNAL_1, EXEC_1, "SYN.C"), ("M", SIGNAL_2, EXEC_2, "SYN.F")])


def case_blank_manifest_sha(root):
    inputs, trusted = fixture(root)
    write(trusted, ("role", "file", "sha256"),
          [dict(role="synthetic", file="case/packets.csv", sha256="")])
    process = trusted_check(inputs, trusted)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report, f"blank trusted SHA accepted: {report}")
    require("Traceback (most recent call last)" not in report, f"uncaught manifest error: {report}")


def case_verifier_missing_and_extra_packets(root):
    inputs, _, output = baseline(root)
    path = inputs / "packets.csv"
    packets = [row for row in table(path, PACKETS) if key(row, PACKAGE) != ("M", SIGNAL_1, EXEC_1)]
    orders = table(inputs / "orders.csv", ORDERS)
    packets.extend(seal([("X", SIGNAL_1, EXEC_1)], orders))
    rewrite(path, PACKETS, packets)
    process = call(VERIFY_OUTPUTS, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report,
            f"extra package must take priority over missing: {report}")
    require("Traceback (most recent call last)" not in report, f"uncaught verifier error: {report}")
    for part in ("X", SIGNAL_1, EXEC_1):
        require(part in report, f"missing extra package {part}: {report}")

def case_verifier_missing_empty_packet(root):
    inputs, _, output = baseline(root)
    path = inputs / "packets.csv"
    packets = [row for row in table(path, PACKETS) if key(row, PACKAGE) != ("M", SIGNAL_1, EXEC_1)]
    rewrite(path, PACKETS, packets)
    process = call(VERIFY_OUTPUTS, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and ("STOP" in report or "UNKNOWN" in report),
            f"verifier accepted missing zero package: {report}")
    require("Traceback (most recent call last)" not in report, f"uncaught verifier error: {report}")
    for part in ("M", SIGNAL_1, EXEC_1):
        require(part in report, f"missing affected package {part}: {report}")

def case_output_exists(root):
    inputs, trusted = fixture(root)
    require(trusted_check(inputs, trusted).returncode == 0, "trusted manifest failed")
    output = root / "output"
    output.mkdir()
    (output / "sentinel").write_text("unchanged", encoding="utf-8")
    process = call(RUN, inputs, output)
    report = process.stdout + process.stderr
    require(process.returncode != 0 and "STOP" in report, f"existing output accepted: {report}")
    require((output / "sentinel").read_text(encoding="utf-8") == "unchanged", "existing output changed")
    require(set(path.name for path in output.iterdir()) == {"sentinel"}, "existing output gained files")


def case_rational_mark(root):
    def alter(data):
        for order_row in data["orders"]:
            if order_row["security_id"] == "SYN.A":
                order_row["signal_mark_usd"] = "1001/100"
                order_row["order_limit_usd"] = "1051/100"
        for holding in data["holdings"]:
            if holding["security_id"] == "SYN.A":
                holding["mark_usd"] = "1001/100"
        for mark in data["markets"][SIGNAL_1][0]:
            if mark["security_id"] == "SYN.A":
                mark["mark_usd"] = "1001/100"
    baseline(root, transform=alter)


def main():
    run_test("full_boundary_refusal_empty_packet", case_baseline)
    run_test("prefix_without_future", case_prefix)
    run_test("order_and_packet_permutation", case_reorder)
    run_test("synthetic_archive_decoys_ignored", case_decoy)
    run_test("unknown_missing_close_preserves_other_packets", case_missing_close)
    run_test("unknown_blank_price_preserves_other_packets", lambda root: case_invalid_market(root, "close_usd", "", "UNKNOWN"))
    run_test("unknown_close_status_preserves_other_packets", lambda root: case_invalid_market(root, "status", "unverified", "UNKNOWN"))
    run_test("inactive_buy_stop_preserves_other_packets", lambda root: case_invalid_market(root, "active", "0", "STOP"))
    run_test("held_at_signal_tamper", case_changed_holdings)
    run_test("missing_holding_unknown", lambda root: case_changed_holdings(root, missing=True))
    run_test("duplicate_holding_stop", lambda root: case_changed_holdings(root, duplicate=True))
    run_test("sale_exceeds_available", case_invalid_sale)
    run_test("duplicate_order", lambda root: case_duplicate(root, "orders"))
    run_test("duplicate_packet", lambda root: case_duplicate(root, "packets"))
    run_test("lost_nonempty_packet", case_lost_packet)
    run_test("lost_empty_packet", lambda root: case_lost_packet(root, empty=True))
    run_test("lost_packet_and_orders_together", lambda root: case_lost_packet(root, remove_orders=True))
    run_test("changed_order_same_key", case_same_key_order_tamper)
    run_test("held_field_changed_before_commitment_vs_holding", case_order_held_mismatch)
    run_test("held_field_changed_after_commitment", case_order_held_commitment_tamper)
    run_test("changed_order_and_packet_trusted_sha", case_joint_order_and_manifest_tamper)
    run_test("same_key_removed_from_fills_and_cost", lambda root: case_output_tamper(root, "joint_delete"))
    run_test("commission_changed_one_millionth_usd", lambda root: case_output_tamper(root, "fee"))
    run_test("refusal_nonzero_commission", case_refusal_fee_tamper)
    run_test("changed_fill_quantity_partial", lambda root: case_fill_quantity_tamper(root, False))
    run_test("false_refusal_inside_limit", lambda root: case_fill_quantity_tamper(root, True))
    run_test("changed_fill_price_within_limit", lambda root: case_fill_price_tamper(root, False))
    run_test("changed_fill_price_outside_limit", lambda root: case_fill_price_tamper(root, True))
    run_test("existing_output_not_overwritten", case_output_exists)
    run_test("later_market_independence", case_later_market_independence)
    run_test("commitment_checked_before_close", case_commitment_before_close)
    run_test("malformed_keyed_order_preserves_other", case_malformed_order_keyed)
    run_test("malformed_packet_missing_preserves_other", lambda root: case_malformed_packet_keyed(root, True))
    run_test("malformed_packet_extra_preserves_other", lambda root: case_malformed_packet_keyed(root, False))
    run_test("blank_trusted_manifest_sha_stop", case_blank_manifest_sha)
    run_test("verifier_missing_zero_packet_stop", case_verifier_missing_empty_packet)
    run_test("verifier_extra_packet_priority_stop", case_verifier_missing_and_extra_packets)
    run_test("exact_rational_mark", case_rational_mark)
    if FAILURES:
        print("FAILURES: " + ", ".join(FAILURES))
        return 1
    print("ALL SYNTHETIC TESTS: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
