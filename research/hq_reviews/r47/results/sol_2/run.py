"""Календарь ликвидности R47 на двух фиксированных пакетах ARCHIVE_R21."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r47.results.sol_2.ledger import (
    Day, Execution, Reserve, Right, Sale, Snapshot, amount, flow, usd,
)


HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
INPUTS = f"{HQ}/r47/inputs"
ORDERS = f"{HQ}/r20/prefix/archive_orders.csv"
FILLS = f"{HQ}/r21/results/terra_a/fills.csv"
EVENTS = f"{HQ}/r21/all_events.csv"
VALUATION = f"{HQ}/r21/results/sol_2/output/expected_daily.csv"
FRAMES = f"{INPUTS}/frames.csv"
SCOPE = "ARCHIVE_R21"
MODELS = ("H", "B", "M")
CASE = ("model", "price", "payout")
DAY_FIELDS = (*CASE, "date")
RATE = Fraction(3, 10_000)
START = Fraction(100_000)
FIRST = ("2019-12-31", "2020-01-02")
SECOND = ("2020-01-31", "2020-02-03")
PACKET_DATES = (FIRST, SECOND)
LIQUIDITY_FIELDS = (
    *DAY_FIELDS, "settled_usd", "reserved_usd", "free_usd", "sales_due_usd", "rights_usd",
    "shortfall_usd", "status", "scope",
)
BRIDGE_FIELDS = (
    *DAY_FIELDS, "free_usd", "reserved_usd", "sales_due_usd", "rights_usd", "equity_usd",
    "nav_minus_free_usd", "nav_usd", "payout_on_close_usd", "free_without_close_payout_usd",
    "status", "scope",
)
SECOND_FIELDS = (
    *DAY_FIELDS, "settled_at_open_usd", "reserved_at_open_usd", "free_at_open_usd", "buy_debit_usd",
    "reserve_released_usd", "sales_added_to_due_usd", "settled_after_execution_usd",
    "free_after_execution_usd", "payout_on_close_usd", "settled_on_close_usd",
    "free_on_close_usd", "status", "scope",
)
SUMMARY_FIELDS = (
    *CASE, "peak_funded_reserve_usd", "peak_required_reserve_usd", "minimum_free_usd",
    "minimum_free_date", "first_shortfall_date", "first_shortfall_usd", "peak_shortfall_usd",
    "last_funded_date", "status", "scope",
)


def _digest(raw):
    return sha256(raw).hexdigest()


def _rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))


def _index(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if not all(key) or key in result:
            raise ValueError(f"{label} invalid or repeated key: {key}")
        result[key] = row
    return result


def _load(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    raw = {}
    for name, digest in pins.items():
        data = (root / name).read_bytes()
        if _digest(data) != digest:
            raise ValueError(f"input_hash: {name}")
        raw[name] = data
    kit = {row["path"]: row["sha256"] for row in _rows(raw[f"{INPUTS}/kit.csv"])}
    handoff = {
        path: digest for digest, path in (line.split() for line in raw[f"{INPUTS}/handoff.sha256"].decode().splitlines())
    }
    if len(kit) != 15 or any(kit.get(path) != pins[path] for path in (ORDERS, FILLS, EVENTS, VALUATION)) or any(
        handoff.get(path) != pins[path] for path in (FRAMES, f"{INPUTS}/kit.csv")
    ):
        raise ValueError("R47 manifest differs")
    return {path: _rows(raw[path]) for path in (ORDERS, FILLS, EVENTS, VALUATION, FRAMES)}


@dataclass(frozen=True)
class Packet:
    reserve: Fraction
    archive_buy: Fraction
    limit_buy: Fraction
    sales: tuple[Sale, ...]


def _packets(orders, fills):
    fields = ("model", "signal", "execution", "security_id")
    orders = _index(orders, fields, "archive orders")
    fills = _index(fills, fields, "archive fills")
    if len(orders) != 67 or orders.keys() != fills.keys():
        raise ValueError("archive order/fill coverage differs")
    grouped = defaultdict(list)
    for (model, signal, execution, sid), order in sorted(orders.items()):
        fill = fills[model, signal, execution, sid]
        requested, filled = int(order["signed_order"]), int(fill["archived_fill"])
        limit = amount(order["order_limit_usd"])
        price = amount(fill["fill_price_usd"])
        if (
            not requested or min(limit, price) <= 0 or abs(filled) > abs(requested)
            or (filled and (filled > 0) != (requested > 0))
            or (filled > 0 and price > limit)
            or (requested < 0 and -requested > int(order["held_at_signal"]))
            or (filled < 0 and price < limit)
        ):
            raise ValueError(f"archive fill differs from its order: {model} {signal} {sid}")
        grouped[model, signal, execution].append((sid, requested, filled, limit, price))
    if grouped.keys() != {(model, *pair) for model in MODELS for pair in PACKET_DATES}:
        raise ValueError("archive packet dates differ")

    result = {}
    for (model, signal, execution), rows in grouped.items():
        if (signal, execution) == FIRST and any(requested < 0 for _, requested, _, _, _ in rows):
            raise ValueError("first packet must contain only purchases")
        result[model, signal] = Packet(
            reserve=sum((q * limit * (1 + RATE) for _, q, _, limit, _ in rows if q > 0), Fraction(0)),
            archive_buy=sum((q * px * (1 + RATE) for _, _, q, _, px in rows if q > 0), Fraction(0)),
            limit_buy=sum((q * limit * (1 + RATE) for _, _, q, limit, _ in rows if q > 0), Fraction(0)),
            sales=tuple(Sale(f"{signal}|{sid}", -q * px * (1 - RATE)) for sid, _, q, _, px in rows if q < 0),
        )
    return result


def _rights(rows, sessions):
    accruals, payouts = defaultdict(list), defaultdict(list)
    fields = ("model", "security_id", "origin")
    claims = _index([row for row in rows if row["type"] == "dividend_entitlement"], fields, "entitlements")
    payments = _index([row for row in rows if row["type"] == "dividend_payment"], fields, "payments")
    if len(claims) + len(payments) != len(rows) or not payments.keys() <= claims.keys():
        raise ValueError("archive rights or payments differ")
    for (model, sid, origin), row in sorted(claims.items()):
        issued = amount(row["amount_usd"])
        if model not in MODELS or origin not in sessions or row["date"] != origin or issued < 0:
            raise ValueError(f"archive entitlement differs: {model} {sid} {origin}")
        key = f"{sid}|{origin}"
        accruals[model, origin].append(Right(key, issued))
        payment = payments.get((model, sid, origin))
        if payment is not None:
            paid_on = payment["date"]
            if paid_on not in sessions or paid_on < origin or amount(payment["amount_usd"]) != issued:
                raise ValueError(f"archive payment differs: {model} {sid} {origin}")
            payouts[model, paid_on].append(key)
    return accruals, payouts


def _days(model, price, payout, sessions, packets, accruals, payouts):
    dates = (FIRST[0], *sessions)
    reserves = {
        signal: (Reserve(signal, packets[model, signal].reserve),) for signal, _ in PACKET_DATES
    }
    executions = {}
    for signal, execution in PACKET_DATES:
        packet = packets[model, signal]
        debit = packet.limit_buy if (signal, execution) == FIRST and price == "LIMIT" else packet.archive_buy
        executions[execution] = (Execution(signal, debit, packet.sales),)
    return [
        Day(
            current, reserves.get(current, ()), executions.get(current, ()),
            tuple(accruals.get((model, current), ())),
            tuple(payouts.get((model, current), ())) if payout == "PLAN" else (),
        )
        for current in dates
    ]


def _liquidity(key, day):
    close = day.closing
    return dict(
        **key, date=day.date, settled_usd=usd(close.settled), reserved_usd=usd(close.reserved),
        free_usd=usd(close.free), sales_due_usd=usd(close.sales_due), rights_usd=usd(close.rights),
        shortfall_usd=usd(close.shortfall), status=day.status, scope=SCOPE,
    )


def _bridge(key, day, equity):
    close = day.closing
    nav = close.settled + close.sales_due + close.rights + equity
    gap = close.reserved + close.sales_due + close.rights + equity
    return dict(
        **key, date=day.date, free_usd=usd(close.free), reserved_usd=usd(close.reserved),
        sales_due_usd=usd(close.sales_due), rights_usd=usd(close.rights), equity_usd=usd(equity),
        nav_minus_free_usd=usd(gap), nav_usd=usd(nav), payout_on_close_usd=usd(day.payout),
        free_without_close_payout_usd=usd(close.free - day.payout), status=day.status, scope=SCOPE,
    )


def _second_execution(key, day):
    opening, movement, execution, closing = day.opening, day.movement, day.after_execution, day.closing
    return dict(
        **key, date=day.date, settled_at_open_usd=usd(opening.settled), reserved_at_open_usd=usd(opening.reserved),
        free_at_open_usd=usd(opening.free), buy_debit_usd=usd(movement.buy_debit),
        reserve_released_usd=usd(movement.reserve_released), sales_added_to_due_usd=usd(movement.sale_added),
        settled_after_execution_usd=usd(execution.settled), free_after_execution_usd=usd(execution.free),
        payout_on_close_usd=usd(day.payout), settled_on_close_usd=usd(closing.settled),
        free_on_close_usd=usd(closing.free), status=day.status, scope=SCOPE,
    )


def _summary(key, result):
    least = min(result.days, key=lambda day: day.closing.free)
    deficit = result.first_deficit
    return dict(
        **key, peak_funded_reserve_usd=usd(max(
            (day.closing.reserved for day in result.days if day.status == "FUNDED"), default=Fraction(0),
        )),
        peak_required_reserve_usd=usd(max(day.closing.reserved for day in result.days)),
        minimum_free_usd=usd(least.closing.free), minimum_free_date=least.date,
        first_shortfall_date=deficit.date if deficit else "NONE",
        first_shortfall_usd=usd(deficit.shortfall) if deficit else "0",
        peak_shortfall_usd=usd(least.closing.shortfall), last_funded_date=result.last_funded.date,
        status="STOP" if deficit else "FUNDED", scope=SCOPE,
    )


def _snapshot(key, result):
    snapshot = result.last_funded
    deficit = result.first_deficit
    return dict(
        **key, scope=SCOPE,
        snapshot_kind="MODEL_CONTINUATION" if result.continuation is not None else "LAST_FUNDED",
        snapshot=dict(
            date=snapshot.date, settled_usd=usd(snapshot.settled),
            reserves=[dict(key=r.key, amount_usd=usd(r.amount)) for r in snapshot.reserves],
            sales_due=[dict(key=s.key, net_usd=usd(s.amount), confirmed_date=s.confirmed_date or "UNKNOWN")
                       for s in snapshot.sales_due],
            rights=[dict(key=r.key, amount_usd=usd(r.amount)) for r in snapshot.rights],
            packet_keys=snapshot.packet_keys, sale_keys=snapshot.sale_keys, right_keys=snapshot.right_keys,
        ),
        first_deficit=None if deficit is None else dict(
            date=deficit.date, shortfall_usd=usd(deficit.shortfall),
            free_before_request_usd=usd(deficit.free_before_request),
            prior_reserve_usd=usd(deficit.prior_reserve), sales_due_usd=usd(deficit.sales_due),
            rights_usd=usd(deficit.rights),
            requested_reserves=[dict(key=r.key, amount_usd=usd(r.amount)) for r in deficit.requested_reserves],
            reasons=deficit.reasons,
        ),
    )


def run(root, output):
    tables = _load(root)
    frames = _index([row for row in tables[FRAMES] if row["scope"] == SCOPE], ("date",), "archive frames")
    sessions = tuple(sorted(key[0] for key in frames))
    if len(sessions) != 22 or (sessions[0], sessions[-1]) != (FIRST[1], SECOND[1]) or any(
        frames[execution,]["signal"] != signal for signal, execution in PACKET_DATES
    ):
        raise ValueError("archive frame dates differ")
    packets = _packets(tables[ORDERS], tables[FILLS])
    accruals, payouts = _rights(tables[EVENTS], set(sessions))
    values = _index(tables[VALUATION], ("book", "date"), "archive equity")
    if values.keys() != {(model, day) for model in MODELS for day in (FIRST[0], *sessions)}:
        raise ValueError("archive equity coverage differs")

    liquidity, bridge, second, summary, snapshots = [], [], [], [], []
    for model in MODELS:
        for price in ("ARCHIVE", "LIMIT"):
            for payout in ("PLAN", "DELAY_ALL"):
                key = dict(model=model, price=price, payout=payout)
                days = _days(model, price, payout, sessions, packets, accruals, payouts)
                result = flow(Snapshot(START), days)
                for day in result.days:
                    liquidity.append(_liquidity(key, day))
                    bridge.append(_bridge(key, day, amount(values[model, day.date]["archive_equity_usd"])))
                    if day.date == SECOND[1]:
                        second.append(_second_execution(key, day))
                summary.append(_summary(key, result))
                snapshots.append(_snapshot(key, result))

    output.mkdir(parents=True, exist_ok=False)
    digests = []
    for name, fields, rows in (
        ("liquidity.csv", LIQUIDITY_FIELDS, liquidity),
        ("nav_bridge.csv", BRIDGE_FIELDS, bridge),
        ("second_execution.csv", SECOND_FIELDS, second),
        ("summary.csv", SUMMARY_FIELDS, summary),
    ):
        path = output / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        digests.append(f"{_digest(path.read_bytes())}  {name}\n")
    path = output / "snapshots.json"
    path.write_text(json.dumps(snapshots, indent=2) + "\n", encoding="utf-8")
    digests.append(f"{_digest(path.read_bytes())}  snapshots.json\n")
    (output / "output.sha256").write_text("".join(digests), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
