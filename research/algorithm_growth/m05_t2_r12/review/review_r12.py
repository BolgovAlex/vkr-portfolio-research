"""Independent, read-only cash and trace audit for M05-T2 (R12)."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
import csv
from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import gzip
from hashlib import sha256
import json
from pathlib import Path

ZERO, START, LIMIT, FEE = D(0), D(100000), D(10000), D(".0003")
HAIRCUT, CENT = D(".208"), D(".01")
QUEUE_SHA = "8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2"
PINS = {
    "protocol.json": "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7",
    "paths.json.gz": "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb",
    "transfer/protocol.json": "c1afffac6a4e55dc678c9f310c27f4cd2c50861c283b005ec6a5321cf17a6337",
    "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73",
}
T1_RESULTS = "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58"
C = "2020-12-31"
WINDOWS = {
    "2017-03-31": ("2018-04-03", 13),
    "2018-04-30": ("2019-05-01", 13),
    C: ("2021-12-31", 12),
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(raw):
    return sha256(raw).hexdigest()


def read(path, pin=None):
    raw = path.read_bytes()
    require(pin is None or pin == sha(raw), f"SHA-256 {path.name}")
    return raw


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def group(rows):
    by_day = defaultdict(list)
    for row in rows:
        by_day[row["day"]].append(row)
    return by_day


def set_quantity(held, name, amount):
    require(amount >= 0, "negative position")
    if amount:
        held[name] = amount
    else:
        held.pop(name, None)


def cash_audit(key, trace, wire, schedules, *, old=False):
    origin, mode, method, mask = key.split("/")
    last, decisions = WINDOWS[origin]
    days = wire["dates"]
    daily = trace["daily_common"]
    require(trace["stop"] is None, "trace stopped")
    require((len(days), days[0], days[-1]) == (253, origin, last), "calendar window")
    require(days == sorted(set(days)) == [row["date"] for row in daily], "mark dates")
    require(len(trace["decisions"]) == len(trace["orders_common"]) == decisions, "decision count")
    require(list(trace["decisions"]) == sorted(schedules), "signal days")
    if not old:
        require(wire["scheduled_exec"] == schedules, "execution calendar")
        require(wire["rights_type"] == ("RightsTape" if origin == C else "LockedDividendTape"), "rights layer")
    for day, _ in trace["orders_common"]:
        require(day in schedules, "order outside signal schedule")
    fills = defaultdict(list)
    for day, issue, units, price, fee in trace["fills_common"]:
        require(day in schedules.values(), "fill outside execution schedule")
        fills[day].append((issue, D(units), D(price), D(fee)))
    require(set(wire["releases"]) == {day for day, rows in fills.items() if any(qty < 0 for _, qty, _, _ in rows)}, "release dates")
    events, grants = group(wire["events"]), group(wire["spin_offs"])
    fractions = {(row["day"], row["parent"]): row["child"] for row in wire["split_fractions"]}
    require(len(fractions) == len(wire["split_fractions"]), "duplicate fraction")
    locked = set(fractions.values()) | {row["child"] for row in wire["spin_offs"]}
    if not old:
        require(set(wire["locked_ids"]) == locked, "locked identifiers")
        require(set(wire["daily_marks"]) == set(days), "daily mark coverage")
    valuation_only = {tuple(item) for item in wire.get("valuation_only", [])}
    aliases = {row["alias"] for row in wire["locked_dividends"]}
    for row in wire["locked_dividends"]:
        require(origin != C and row["alias"] in locked, "locked cash type")
        require(any(g["child"] == row["alias"] and g["parent"] == row["child"]
                    and g["numerator"] == g["denominator"] == 1 for g in grants[row["day"]]), "locked cash grant")
        require(not any(e["id"] == row["child"] and D(e["cash_usd"] or 0) for e in events[row["day"]]), "locked cash double counted")
    require(set(events) | set(grants) | {day for day, _ in fractions} <= set(days), "right outside window")
    held, claims, seen, pending = {}, {}, set(), defaultdict(D)
    acq = paid = buys = sells = fees = ZERO
    credits = 0
    cash = START
    for day, row in zip(days, daily, strict=True):
        cash += pending.pop(day, ZERO)
        opening = set(held)
        for event in sorted(events[day], key=lambda item: item["id"]):
            issue = event["id"]
            if issue not in opening:
                continue
            require(issue in held and issue not in locked and not (event["basis_failure"] or event["cash_failure"]),
                    f"{day}: unresolved held event")
            multiplier, dividend = D(event["split_ratio"]), D(event["cash_usd"] or 0)
            require(multiplier > 0 and not (multiplier != 1 and dividend), "quantity and cash terms")
            qty = held[issue] * multiplier
            if (day, issue) in fractions:
                qty, residual = divmod(qty, D(1))
                fragment = fractions[day, issue]
                set_quantity(held, fragment, held.get(fragment, ZERO) + residual)
            set_quantity(held, issue, qty)
            if dividend:
                due = event["payable_on"]
                identity = day, issue
                require(qty > 0 and dividend > 0 and due >= day and identity not in seen, "entitlement")
                require(date.fromisoformat(due).isoformat() == due, "cash due date")
                amount = qty * dividend
                claims[identity] = due, amount
                seen.add(identity)
                acq += amount
        for grant in sorted(grants[day], key=lambda item: item["parent"]):
            child = grant["child"]
            qty = held.get(grant["parent"], ZERO) * D(grant["numerator"]) / D(grant["denominator"])
            set_quantity(held, child, held.get(child, ZERO) + qty)
        for issue, units, price, fee in fills[day]:
            value = units * price
            require(issue not in locked and (day, issue) not in valuation_only
                    and units and units == units.to_integral_value()
                    and price > 0 and fee == abs(value) * FEE, f"{day}: fee or fill")
            if not old:
                require(price == D(wire["daily_marks"][day][issue]), f"{day}: fill price")
            fees += fee
            set_quantity(held, issue, held.get(issue, ZERO) + units)
            if units > 0:
                require(cash >= value + fee, f"{day}: insufficient available cash")
                cash -= value + fee
                buys += value
            else:
                release = wire["releases"][day]
                require(release > day, "sale not subsequent")
                pending[release] += -value - fee
                sells -= value
        for identity, (due, amount) in list(claims.items()):
            if due <= day:
                cash += amount
                paid += amount
                credits += 1
                del claims[identity]
        rights = sum((amount for _, amount in claims.values()), ZERO)
        unsettled = sum(pending.values(), ZERO)
        day_marks = wire["daily_marks"][day] if not old else wire["terminal_marks"] if day == last else None
        if day_marks is None:
            equity = D(row["marked_positions_usd"])
        else:
            require(set(held) <= set(day_marks), f"{day}: mark coverage")
            values = {issue: qty * D(day_marks[issue]) for issue, qty in held.items()}
            equity = sum(values.values(), ZERO)
            recorded_locked = D(row.get("locked_economic_value_usd", "0"))
            require(sum((values.get(issue, ZERO) for issue in locked), ZERO) == recorded_locked, f"{day}: locked marks")
        amounts = {
            "settled_cash_usd": cash, "unsettled_sales_usd": unsettled,
            "marked_positions_usd": equity, "dividend_receivables_usd": rights,
            "receivable_count": len(claims), "position_count": len(held),
        }
        for field, amount in amounts.items():
            require(D(row[field]) == amount, f"{day}: {field}")
        nav = cash + unsettled + equity + rights
        require(cash >= 0 and D(row["nav_usd"]) == nav, f"{day}: NAV")
    if not old:
        require(all(D(wire["terminal_marks"][issue]) == D(day_marks[issue]) for issue in held), "terminal marks")
    require(acq == rights + paid and len(seen) == len(claims) + credits, "claim roll-forward")
    a = trace["accounting_full_own_trace"]
    for field, amount in {
        "traded_notional_usd": buys + sells, "fees_usd": fees,
        "released_dividend_claims": credits, "gross_distributions_usd": paid,
        "ending_receivables_usd": rights, "ending_unsettled_sales_usd": unsettled,
    }.items():
        require(D(a[field]) == amount, field)
    require(fees == D(trace["fees_on_common_dates_usd"]), "fees on observed dates")
    require(D(trace["nav_on_common_last_mark_usd"]) == nav, "terminal NAV")
    loss = START - nav + HAIRCUT * equity + rights
    result = {
        "nav_usd": nav, "settled_cash_usd": cash, "unsettled_sales_usd": unsettled,
        "marked_positions_usd": equity, "dividend_receivables_usd": rights,
        "locked_economic_value_in_equity_usd": sum((values.get(issue, ZERO) for issue in locked), ZERO),
        "locked_cash_value_in_equity_usd": sum((values.get(issue, ZERO) for issue in aliases), ZERO),
        "rights_accrued_usd": acq, "rights_paid_usd": paid, "paid_claims": credits,
        "open_claims": len(claims), "turnover_usd": buys + sells, "fees_usd": fees,
        "loss_after_writeoff_usd": loss, "slack_usd": LIMIT - loss + rights,
        "orders": sum(len(orders) for _, orders in trace["orders_common"]),
        "fills": len(trace["fills_common"]), "decisions": decisions, "marks": len(days),
        "transitions": len(days) - 1, "status": "PASS" if loss <= LIMIT else "FAIL",
    }
    return result


def cent_test(key, trace, wire, schedules, *, old=False):
    changed = deepcopy(trace)
    sample = next((row for row in changed["daily_common"] if D(row["dividend_receivables_usd"]) >= CENT), None)
    if sample is None:
        sample = next(row for row in changed["daily_common"] if D(row["settled_cash_usd"]) >= CENT)
        move = -CENT
    else:
        move = CENT
    sample["settled_cash_usd"] = str(D(sample["settled_cash_usd"]) + move)
    sample["dividend_receivables_usd"] = str(D(sample["dividend_receivables_usd"]) - move)
    try:
        cash_audit(key, changed, wire, schedules, old=old)
    except ValueError as exc:
        require(str(exc) == f"{sample['date']}: settled_cash_usd", f"wrong cent rejection: {exc}")
    else:
        raise ValueError("NAV-neutral cent transfer accepted")

def sources(root, queue_path):
    base = root / "research/algorithm_growth/annual_joint_caps"
    data = {rel: read(base / rel, pin) for rel, pin in PINS.items()}
    plan = json.loads(data["protocol.json"])
    transfer = json.loads(data["transfer/protocol.json"])
    require(transfer["base_protocol_sha256"] == PINS["protocol.json"], "transfer base")
    reports = json.loads(gzip.decompress(data["transfer/paths.json.gz"]))
    reports[C] = json.loads(gzip.decompress(data["paths.json.gz"]))
    references = {}
    schedules = {}
    protocols = {}
    for origin in WINDOWS:
        sha_input = data["protocol.json"]
        if origin != C:
            sha_input += b"\0" + data["transfer/protocol.json"] + b"\0" + origin.encode()
        protocols[origin] = sha(sha_input)
        for report in reports[origin]:
            mode = report["mode"]
            require(report["protocol_sha256"] == protocols[origin], "archive protocol")
            schedules[origin, mode] = report["scheduled_exec"]
            for method in ("kelly", "markowitz"):
                books = report["results"][f"conservative/{method}/20"]
                require(set(books) == set(plan["access"]), "archive mask coverage")
                references.update({f"{origin}/{mode}/{method}/{mask}": row for mask, row in books.items()})
    require(len(references) == 90, "archive key coverage")
    multiplicities = Counter(row["trace_sha256"] for row in references.values())
    require(len(multiplicities) == 85 and Counter(multiplicities.values()) == {1: 82, 2: 1, 3: 2}, "archive aliases")
    queue = list(csv.DictReader(read(queue_path, QUEUE_SHA).decode().splitlines()))
    require(len(queue) == len({row["key"] for row in queue}) == 87, "queue full keys")
    require([row["batch"] for row in queue] == list("PP" + "B"*26 + "A"*30 + "C"*29), "queue stages")
    require([row["key"] for row in queue[:2]] == [
        "2018-04-30/0/kelly/base", "2020-12-31/0/kelly/pair_24"], "P order")
    for item in queue:
        reference = references[item["key"]]
        pin = reference["trace_sha256"]
        require(item["trace_sha256"] == pin and int(item["same_digest_rows"]) == multiplicities[pin], "queue binding")
    return plan, references, schedules, protocols, queue


def expected_selection(key):
    origin, mode, method, mask = key.split("/")
    return dict(calendar_origin=origin, mode=int(mode), profile="conservative", method=method, ceiling_percent=20, mask=mask)


def authenticate_result(row, key, expected, protocol, witness_raw, attempt_path):
    require(row["key"] == key and row["selected"] == expected_selection(key), "selection binding")
    require(row["expected_trace_sha256"] == row["trace_sha256"] == expected and row["protocol_sha256"] == protocol, "receipt pins")
    require(sha(witness_raw) == row["witness_sha256"], "witness SHA")
    wire = json.loads(witness_raw)
    require(wire["key"] == key and wire["trace_sha256"] == expected, "witness key")
    if "protocol_sha256" in wire:
        require(wire["protocol_sha256"] == protocol, "witness protocol")
    require(attempt_path.name.startswith("attempt-"), "path attempt binding")
    return wire


def reject_selection_tamper(row, key, expected, protocol, wire, path, aliases):
    probes = []
    removed = deepcopy(row)
    del removed["selected"]["mask"]
    probes.append(("mask_omission", removed, key))
    if aliases:
        probes.append(("digest_alias_substitution", row, next(iter(aliases))))
    for probe, altered, expected_key in probes:
        try:
            authenticate_result(altered, expected_key, expected, protocol, wire, path)
        except ValueError as exc:
            require(str(exc) == "selection binding", f"wrong rejection: {probe}")
        else:
            raise ValueError(f"{probe} accepted")
    return [entry[0] for entry in probes]


def crosscheck(values, archive):
    for field in ("nav_usd", "fees_usd", "orders", "fills", "marks"):
        require(D(values[field]) == D(archive[field]), f"archive {field}")
    require(values["marked_positions_usd"] == D(archive["retained_equity_usd"]), "archive E")
    require(values["decisions"] == archive["signals"], "archive decisions")
    require(values["loss_after_writeoff_usd"] == D(archive["loss_usd"]) + HAIRCUT * D(archive["retained_equity_usd"])
            + values["dividend_receivables_usd"], "stress identity")


def replay_t1(t1, books, refs, schedules, queue):
    r = read(t1 / "research/algorithm_growth/m05_t1_r10/evidence/results.json", T1_RESULTS)
    saved = {}
    known = set(refs) - {row["key"] for row in queue}
    for control in json.loads(r)["results"]:
        stem = control["book"]
        key = "2018-04-30/0/" + stem.replace("-", "/")
        archive = refs[key]
        pin = archive["trace_sha256"]
        require(pin == control["trace_sha256"], "T1 trace pin")
        raw = read(books / f"{stem}.trace.json", pin)
        trace = json.loads(raw)
        wire = json.loads(read(books / f"{stem}.witness.json", control["witness_sha256"]))
        require(wire["trace_sha256"] == pin, "T1 witness pin")
        cal = schedules["2018-04-30", 0]
        values = cash_audit(key, trace, wire, cal, old=True)
        crosscheck(values, archive)
        require(Q(values["loss_after_writeoff_usd"]) == Q(control["loss_after_writeoff_usd"]), "T1 loss")
        cent_test(key, trace, wire, cal, old=True)
        saved[key] = {**values, "trace_sha256": pin}
    require(set(saved) == known, "T1 + queue partition")
    return saved


def replay_t2(key, path, refs, schedules, protocols, ordinal, group):
    sel = expected_selection(key)
    archive = refs[key]
    pin = archive["trace_sha256"]
    protocol = protocols[sel["calendar_origin"]]
    result = json.loads(read(path / "result.json"))
    require(result["ordinal"] == ordinal and result["group"] == group and result["engine_calls"] == 1, "attempt counters")
    require(path.parent.name == f"{ordinal:02d}-{key.replace('/', '-')}", "attempt key directory")
    trace_raw = read(path / "trace.json", pin)
    wire_raw = read(path / "witness.json")
    wire = authenticate_result(result, key, pin, protocol, wire_raw, path)
    trace = json.loads(trace_raw)
    call = json.loads(read(path / "call.json"))
    for field in ("ordinal", "group", "key", "expected_trace_sha256", "protocol_sha256", "selected", "adapter_commit"):
        require(result[field] == call[field] == wire[field], f"attempt binding: {field}")
    require(result["mask_sha256"] == call["mask_sha256"], "mask digest")
    if sel["mask"] == "base":
        require(call["mask_sha256"] == sha(canonical([])), "base denied no orders")
    report = json.loads(read(path / "native-report.json", result["native_report_sha256"]))
    require(report["protocol_sha256"] == protocol and report["mode"] == sel["mode"]
            and report["prefix_checks"] == 0
            and report["results"] == {f"conservative/{sel['method']}/20": {sel["mask"]: archive}}, "native result binding")
    require(sha(canonical(trace)) == pin, "canonical trace SHA")
    schedule = schedules[sel["calendar_origin"], sel["mode"]]
    values = cash_audit(key, trace, wire, schedule)
    crosscheck(values, archive)
    cent_test(key, trace, wire, schedule)
    require(result["status"] == values["status"], "stress decision")
    if result.get("metrics"):
        for field in (
            "nav_usd", "settled_cash_usd", "unsettled_sales_usd", "marked_positions_usd",
            "dividend_receivables_usd", "loss_after_writeoff_usd", "turnover_usd", "fees_usd"
        ):
            require(Q(result["metrics"][field]) == Q(values[field]), f"adapter metrics: {field}")
    aliases = [other for other, view in refs.items() if other != key and view["trace_sha256"] == pin]
    probes = reject_selection_tamper(result, key, pin, protocol, wire_raw, path, aliases)
    return {**values, "trace_sha256": pin, "witness_sha256": sha(wire_raw), "rejected": probes}


def laws(plan, observed):
    output = []
    for origin in WINDOWS:
        for method in ("kelly", "markowitz"):
            for family, masks in plan["families"].items():
                lower, upper = [Q(0), Q(0)], [Q(0), Q(0)]
                for mode, mass in enumerate((Q(1, 9), Q(4, 9), Q(4, 9))):
                    for mask in ("base", *masks):
                        a, b = (mass, -mass) if mask == "base" else (Q(0), mass / 2)
                        status = observed.get(f"{origin}/{mode}/{method}/{mask}", {}).get("status", "UNKNOWN")
                        if status == "FAIL":
                            lower[0] += a
                            lower[1] += b
                        if status != "PASS":
                            upper[0] += a
                            upper[1] += b
                output.append(dict(calendar_origin=origin, method=method, family=family,
                                   lower_intercept=lower[0], lower_q_coefficient=lower[1],
                                   upper_intercept=upper[0], upper_q_coefficient=upper[1]))
    return output


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--queue", type=Path, required=True)
    parser.add_argument("--t1", type=Path, required=True)
    parser.add_argument("--t1-books", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--complete", action="store_true")
    parser.add_argument("--table", type=Path)
    parser.add_argument("--laws", type=Path)
    parser.add_argument("--candidate")
    args = parser.parse_args()
    plan, refs, schedules, protocols, queue = sources(args.base, args.queue)
    input_manifest = args.run / "inputs.json"
    if args.candidate:
        input_raw = read(input_manifest)
        launch = json.loads(input_raw)
        require(launch["adapter_commit"] == args.candidate and launch["queue_sha256"] == QUEUE_SHA, "launch revision")
        require(set(launch["route_types"]) == set(protocols), "launch routes")
        for day, expected in protocols.items():
            route = launch["route_types"][day]
            require(route["protocol_sha256"] == expected
                    and route["rights_type"] == ("RightsTape" if day == C else "LockedDividendTape")
                    and route["route"] == ([] if day == C else ["origin_override", "transfer_path"]), "launch route")
        for source in launch["imports"].values():
            read(Path(source["path"]), source["sha256"])
    else:
        input_raw = None
    with localcontext() as decimal:
        decimal.prec = 40
        observed = replay_t1(args.t1, args.t1_books, refs, schedules, queue)
        targets = {record["key"]: record for record in queue}
        require(set(args.only) <= set(targets), "requested target")
        paths = {}
        for file in sorted(args.run.glob("*/attempt-*/result.json")):
            row = json.loads(read(file))
            if row["status"] not in {"PASS", "FAIL"}:
                continue
            key = row["key"]
            require(key in targets and key not in paths, "duplicate or foreign accepted key")
            paths[key] = file.parent
        for ordinal, (key, target) in enumerate(targets.items(), 1):
            if key in paths and (not args.only or key in args.only):
                observed[key] = replay_t2(key, paths[key], refs, schedules, protocols, ordinal, target["batch"])
        if args.only:
            require(set(args.only) <= set(observed), "requested replay missing")
        if args.complete:
            require(len(observed) == 90, "replay coverage")
    counts = Counter(view["status"] for view in observed.values())
    bounds = laws(plan, observed)
    if args.laws:
        fields = ("lower_intercept", "lower_q_coefficient", "upper_intercept", "upper_q_coefficient")
        def index(rows):
            return {(row["calendar_origin"], row["method"], row["family"]): tuple(Q(row[f]) for f in fields)
                    for row in rows}
        recorded = json.loads(read(args.laws))
        require(len(recorded) == 12 and index(recorded) == index(bounds), "submission law bounds")
    if args.table:
        result = list(csv.DictReader(read(args.table).decode().splitlines()))
        require(len(result) == len({row["key"] for row in result}) == 90, "submission full keys")
        for row in result:
            key = row["key"]
            expected = refs[key]["trace_sha256"]
            require(row["trace_sha256"] == expected and row["status"] == observed.get(key, {}).get("status", "UNKNOWN"), "submission pin/status")
            if key in observed:
                names = {"equity_usd": "marked_positions_usd", "R_usd": "dividend_receivables_usd"}
                for field in ("nav_usd", "settled_cash_usd", "unsettled_sales_usd", "equity_usd",
                              "R_usd", "loss_after_writeoff_usd"):
                    require(Q(row[field]) == Q(observed[key][names.get(field, field)]), f"submission {key} {field}")
    print(json.dumps({
        "verified_rows": len(observed), "verified_t2_rows": len(observed) - 3,
        "distinct_reference_hashes": len({r["trace_sha256"] for r in refs.values()}),
        "daily_component_rows": sum(row["marks"] for row in observed.values()),
        "pass": counts["PASS"], "fail": counts["FAIL"], "unknown": 90 - len(observed),
        "universal_status": "FAIL" if counts["FAIL"] else "PASS" if len(observed) == 90 else "UNKNOWN",
        "laws": bounds, "books": observed, "new_ledger_calls": 0,
        "queue_sha256": QUEUE_SHA, "candidate": args.candidate,
        "inputs_sha256": sha(input_raw) if input_raw is not None else None,
    }, default=str, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
