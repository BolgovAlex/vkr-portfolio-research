#!/usr/bin/env python3
"""Independent R22 packet check without execution or fee data."""
import csv
import hashlib
import importlib.util
import io
import json
import sys
from datetime import date
from pathlib import Path

KIT_SHA = "14195d2ea72068f95c6942d8dad698f661245ab6122a25d85f680c51e72324e1"
MODULE_SHA = "f8dd92f390074a0d50d26cefb2947a54945c5180584db5eb6396709edc45546f"
SIGNALS = ("2019-12-31", "2020-01-31")
BOOKS = ("H", "B", "M")
PACKAGE = ("model", "signal", "execution")
TRADE = PACKAGE + ("security_id",)
FIELDS = TRADE + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
PACKET_FIELDS = PACKAGE + ("order_count", "orders_sha256")

def need(condition, message):
    if not condition:
        raise ValueError(message)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def table(raw, fields):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    need(reader.fieldnames == list(fields), "header " + repr(reader.fieldnames))
    result = list(reader)
    need(all(None not in row and all(v is not None for v in row.values()) for row in result), "row shape")
    return result

def index(rows, fields):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        need(all(isinstance(v, str) and v and v == v.strip() for v in key), "invalid key " + repr(key))
        need(key not in result, "duplicate key " + repr(key))
        result[key] = row
    return result

def verified_inputs(window, root, kit_path, module_path):
    kit_raw = kit_path.read_bytes()
    need(sha(kit_raw) == KIT_SHA, "kit SHA")
    kit = table(kit_raw, ("role", "file", "sha256"))
    own = [row for row in kit if row["role"] == "terra_a"]
    manifest = index(own, ("file",))
    raw = {}
    for name in ("calendar.csv", "packets.csv", "orders.csv"):
        key = (window + "/" + name,)
        need(key in manifest, "missing kit row " + repr(key))
        raw[name] = (root / name).read_bytes()
        need(sha(raw[name]) == manifest[key]["sha256"], "input SHA " + name)
    need(sha(module_path.read_bytes()) == MODULE_SHA, "packets.py SHA")
    return raw

def check(window, root, kit_path, module_path):
    raw = verified_inputs(window, root, kit_path, module_path)
    calendar = table(raw["calendar.csv"], ("date",))
    days = []
    for row in calendar:
        day = date.fromisoformat(row["date"])
        need(day.isoformat() == row["date"], "calendar ISO")
        days.append(day)
    need(days and all(a < b for a, b in zip(days, days[1:])), "calendar order")
    need(days[0].isoformat() == "2019-12-31", "calendar start")
    end = "2020-01-31" if window == "prefix" else "2020-02-03"
    need(days[-1].isoformat() == end, "calendar end")
    expected = set()
    for signal in SIGNALS:
        day = date.fromisoformat(signal)
        if day > days[-1]:
            continue
        need(day in days, "missing expected signal " + signal)
        pos = days.index(day)
        if pos + 1 < len(days):
            expected.update((book, signal, days[pos + 1].isoformat()) for book in BOOKS)
    packets = table(raw["packets.csv"], PACKET_FIELDS)
    orders = table(raw["orders.csv"], FIELDS)
    packet_map = index(packets, PACKAGE)
    order_map = index(orders, TRADE)
    need(packet_map.keys() == expected, "packet schedule " + repr(sorted(set(packet_map) ^ expected)))
    for key, row in order_map.items():
        need(key[:3] in expected, "order outside packet " + repr(key))
        need(int(row["signed_order"]) != 0, "zero order " + repr(key))
    for key in sorted(expected):
        entries = [tuple(order_map[t][name] for name in FIELDS) for t in sorted(order_map) if t[:3] == key]
        canonical = json.dumps([key, entries], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        need(packet_map[key]["order_count"] == str(len(entries)), "order count " + repr(key))
        need(packet_map[key]["orders_sha256"] == sha(canonical), "order commitment " + repr(key))
    spec = importlib.util.spec_from_file_location("r22_packets_validation", module_path)
    need(spec is not None and spec.loader is not None, "packets.py loader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.verify(packets, orders)
    if window == "prefix":
        need(not (root / "market" / "2020-01-31").exists(), "future market in prefix")
    print(window + " PACKETS=" + str(len(packets)) + " ORDERS=" + str(len(orders))
          + " SCHEDULE=PASS SHA=PASS COMMITMENTS=PASS VERIFY=PASS")
    print(window + " EMPTY_PACKETS=" + str(sum(r["order_count"] == "0" for r in packets)))

def compare(prefix, full):
    p_packets = table((prefix / "packets.csv").read_bytes(), PACKET_FIELDS)
    f_packets = table((full / "packets.csv").read_bytes(), PACKET_FIELDS)
    p_orders = table((prefix / "orders.csv").read_bytes(), FIELDS)
    f_orders = table((full / "orders.csv").read_bytes(), FIELDS)
    pm, fm = index(p_packets, PACKAGE), index(f_packets, PACKAGE)
    po, fo = index(p_orders, TRADE), index(f_orders, TRADE)
    need(all(key in fm and fm[key] == row for key, row in pm.items()), "shared packets")
    need(all(key in fo and fo[key] == row for key, row in po.items()), "shared orders")
    print("COMMON_PACKETS=" + str(len(pm)) + " COMMON_ORDERS=" + str(len(po)) + " EXACT_ROWS=PASS")

def main(argv):
    if len(argv) == 6 and argv[1] == "single" and argv[2] in ("prefix", "full"):
        check(argv[2], Path(argv[3]), Path(argv[4]), Path(argv[5]))
    elif len(argv) == 4 and argv[1] == "compare":
        compare(Path(argv[2]), Path(argv[3]))
    else:
        raise ValueError("usage: single WINDOW INPUT KIT PACKETS_PY | compare PREFIX FULL")

if __name__ == "__main__":
    try:
        main(sys.argv)
    except FileNotFoundError as exc:
        print("UNKNOWN " + str(exc), file=sys.stderr)
        sys.exit(2)
    except (OSError, ValueError, KeyError, TypeError, UnicodeError, csv.Error) as exc:
        print("STOP " + str(exc), file=sys.stderr)
        sys.exit(1)
