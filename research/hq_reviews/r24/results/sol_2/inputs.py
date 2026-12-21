"""Прием трех таблиц R24 и сверка полных ключей по разрешенному архиву"""

from collections import defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess

from controls import DATES, ORDERS_HEADER

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
REPO = HERE.parents[4]
INPUT_PATH = "research/hq_reviews/r24/inputs"
ASSIGNMENT = "5a955206ba601a0da34e2921781e3841cddefc82"
ORDER_KEY = ("execution", "security_id", "side", "model")
PACKET_KEY = ("model", "signal", "execution")
POSITION_KEY = (*PACKET_KEY, "security_id")
ACCOUNT_HEADER = (
    *PACKET_KEY, "orders", "signal_nav_usd", "signal_cash_usd", "reserved_usd",
    "payment_after_trades_usd", "closing_rights_usd", "archive_cash_usd",
    "archive_pending_usd", "archive_equity_usd", "archive_fee_usd", "archive_nav_usd",
)
POSITION_HEADER = (*POSITION_KEY, "held", "close_usd", "signal_mark_usd")
ORDER_SOURCE = "r20/prefix/archive_orders.csv"
STATE_SOURCE = "r22/results/sol_2/output/full/state.csv"
HOLDINGS_SOURCE = "r22/results/sol_2/output/full/holdings.csv"


def digest(data):
    return sha256(data).hexdigest()


def stop(issues, source, reason, **key):
    issues.append({"status": "STOP", "source": source, "reason": reason, **key})


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rows(data, header=None, *, check_width=True):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
    names = tuple(reader.fieldnames or ())
    require(names and len(set(names)) == len(names), "header")
    require(header is None or names == tuple(header), "header")
    items = list(reader)
    if check_width:
        require(all(complete_row(item) for item in items), "row_width")
    return items


def complete_row(item):
    return None not in item and all(value is not None for value in item.values())


def index(items, names):
    result = {}
    for item in items:
        key = tuple(item[name] for name in names)
        require(key not in result, "duplicate_key")
        result[key] = item
    return result


def pins():
    spec = json.loads((HERE / "input_pins.json").read_bytes())
    require(spec["assignment_commit"] == ASSIGNMENT and spec["role"] == "sol_2" and spec["market"] == "US",
            "assignment_pin")
    return spec


def expected_rows(name, sha):
    raw = subprocess.check_output(
        ["git", "-C", REPO, "show", f"{ASSIGNMENT}:{INPUT_PATH}/{name}"], stderr=subprocess.DEVNULL,
    )
    require(digest(raw) == sha, "reference_hash")
    return raw


def verified_table(folder, name, sha, header, names, issues):
    """На STOP использовать лишь принятые строки, совпадающие с закрепленной ревизией"""
    try:
        raw = (folder / name).read_bytes()
    except OSError:
        stop(issues, name, "missing_or_unreadable_table")
        return []
    if digest(raw) == sha:
        return rows(raw, header)
    stop(issues, name, "table_hash")
    try:
        locked = index(rows(expected_rows(name, sha), header), names)
        received = defaultdict(list)
        for row in rows(raw, header, check_width=False):
            key = tuple(row[col] for col in names)
            if all(key):
                received[key].append(row)
            else:
                stop(issues, name, "unindexed_row")
    except (ValueError, KeyError, csv.Error, OSError, subprocess.CalledProcessError):
        stop(issues, name, "unresolved_rows")
        return []
    clean = []
    for key, locked_row in locked.items():
        matched = received.pop(key, [])
        if matched == [locked_row]:
            clean.append(matched[0])
        else:
            reason = "changed_row" if matched else "missing_row"
            if any(not complete_row(item) for item in matched):
                reason = "row_width"
            stop(issues, name, reason, **dict(zip(names, key)))
    for key in received:
        stop(issues, name, "unexpected_row", **dict(zip(names, key)))
    return clean


def archive(spec, path, issues):
    try:
        raw = (HQ.parent / path).read_bytes()
        require(digest(raw) == spec["sources_relative_to_hq_reviews"][path], "source_hash")
        return rows(raw)
    except (ValueError, OSError, KeyError, csv.Error) as exc:
        reason = "source_hash" if str(exc) == "source_hash" else "unreadable_source"
        stop(issues, path, reason)
        return []


@dataclass
class Inputs:
    orders: list
    accounts: dict
    positions: dict
    known_orders: set
    known_positions: set
    opening: dict
    issues: list


def load(folder):
    spec, issues = pins(), []
    for name in ("kit.csv", "sources.csv"):
        key = f"{INPUT_PATH}/{name}"
        try:
            require(digest((folder / name).read_bytes()) == spec["protocol_and_manifests"][key],
                    "manifest_hash")
        except (ValueError, OSError):
            stop(issues, name, "manifest_unavailable_or_hash")
    locked = spec["prepared"]
    orders = verified_table(folder, "orders.csv", locked["orders.csv"], ORDERS_HEADER, ORDER_KEY, issues)
    account_rows = verified_table(folder, "accounts.csv", locked["accounts.csv"], ACCOUNT_HEADER, PACKET_KEY, issues)
    position_rows = verified_table(folder, "positions.csv", locked["positions.csv"], POSITION_HEADER, POSITION_KEY, issues)
    order_index = archive(spec, ORDER_SOURCE, issues)
    position_index = archive(spec, HOLDINGS_SOURCE, issues)
    state_index = archive(spec, STATE_SOURCE, issues)

    known_orders = {
        (row["execution"], row["security_id"], "BUY" if int(row["signed_order"]) > 0 else "SELL", row["model"])
        for row in order_index
    }
    known_positions = {
        (row["model"], row["signal"], DATES[row["signal"]], row["security_id"])
        for row in position_index
    }
    opening = index(state_index, ("model", "signal"))
    for source, keys, size in (
        (ORDER_SOURCE, known_orders, 67), (HOLDINGS_SOURCE, known_positions, 106), (STATE_SOURCE, opening, 6),
    ):
        if len(keys) != size:
            stop(issues, source, "archive_keys_unproved")
    return Inputs(orders, index(account_rows, PACKET_KEY), index(position_rows, POSITION_KEY),
                  known_orders, known_positions, opening, issues)
