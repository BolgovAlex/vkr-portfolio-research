"""Проверка полноты событий, движение прав и цена ошибки начисления R54."""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "66bbe6a432e4d31c155669e1b73d6e2ecda2b981"
HERE = Path(__file__).resolve().parent
R54 = "research/hq_reviews/r54/inputs"
sys.path.insert(0, str(HERE))

from bridge import (
    CERT_FIELDS, SESSION, SCOPE, certified_events, entitlements, integer, load_certificate, postings,
    read_bytes, require, rows,
)

MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
METHODS = ("LOCKED", "RESTATED")
POLICIES = ("KEEP", "PLAN_CLOSE")


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        path = Path(relative)
        require(path.parent.as_posix() == R54, f"вход вне передачи {relative}")
        body = read_bytes(root / R54, path.name)
        require(hashlib.sha256(body).hexdigest() == expected, f"хеш передачи {relative}")


def income_tables(folder):
    income, journal, strict = [], [], []
    for model in MODELS:
        for policy in POLICIES:
            result = entitlements(folder, model, policy)
            require(result["old_micro"] + result["earned_micro"] == result["paid_micro"] + result["open_micro"],
                    f"баланс прав {model}/{policy}")
            key = dict(scope=SCOPE, model=model, policy=policy)
            income.append(dict(**key, **result))
            for p in postings(folder, model, policy):
                journal.append(dict(
                    **key, security_id=p.sid, origin=p.origin, kind=p.kind,
                    phase="PRE_TRADE" if p.kind == "NEW" else "OPENING_CARRY",
                    payment_phase="POST_TRADE_CLOSE" if not p.opened else "",
                    held_before=p.held, rate_micro=p.rate, old_micro=p.old, earned_micro=p.earned, paid_micro=p.paid,
                    open_micro=p.open_amount, status="OPEN" if p.opened else "PAID_CONDITIONAL",
                ))
        try:
            entitlements(folder, model, "STRICT")
        except ValueError as error:
            require("FE_NONSESSION" in str(error), f"остановка FE {model}")
            strict.append(dict(scope=SCOPE, model=model, policy="STRICT", status="STOP", reason=str(error)))
        else:
            raise ValueError(f"STOP: STRICT пропустил FE {model}")
    return income, journal, strict


def expected_stop(certificate, universe, declarations, reason):
    try:
        certified_events(certificate, universe, declarations)
    except ValueError as error:
        require(reason in str(error), f"причина остановки при пропуске: {error}")
        return str(error)
    raise ValueError("STOP: неполное свидетельство принято")


def encode_csv(fields, records):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode("utf-8")


def missing_declarations(folder, witness, journal):
    certificate = read_bytes(folder, "certificate.csv")
    universe = read_bytes(folder, "universe.csv")
    original = read_bytes(folder, "events.csv")
    cert = rows(certificate, "certificate.csv", CERT_FIELDS)[0]
    earned = {
        (r["model"], r["security_id"]): r["earned_micro"]
        for r in journal if r["policy"] == "KEEP" and r["kind"] == "NEW"
    }
    output = []
    lines = original.splitlines(keepends=True)
    for sid, event in sorted(witness.declarations.items()):
        prefix = f"{SESSION},{sid},".encode("utf-8")
        kept = [line for line in lines if not line.startswith(prefix)]
        require(len(lines) - len(kept) == 1, f"одна пропущенная строка {sid}")
        missing = b"".join(kept)
        digest_error = expected_stop(certificate, universe, missing, "SHA-256 events.csv")
        with_new_hash = encode_csv(CERT_FIELDS, [dict(cert, events_sha256=hashlib.sha256(missing).hexdigest())])
        coverage_error = expected_stop(with_new_hash, universe, missing, sid)
        impacts = {model: -earned.get((model, sid), 0) for model in MODELS}
        output.append(dict(
            scope=SCOPE, security_id=sid, declared=event.event_type, rate_micro=event.rate, status="STOP",
            original_certificate_error=digest_error, updated_digest_error=coverage_error,
            erroneous_none_changes_money=any(impacts.values()),
            open_count_delta_per_model_if_none=-int(event.event_type == "CASH"),
            **{f"{m}_earned_open_nav_delta_micro": impacts[m] for m in MODELS},
        ))
    return output


class Ticket(NamedTuple):
    held: int
    change: int
    limit: int | None

    def fill(self, price):
        if self.limit is None:
            return 0
        if (self.change > 0 and price <= self.limit) or (self.change < 0 and price >= self.limit):
            return self.change
        return 0


class EventQuote(NamedTuple):
    sid: str
    tick: int
    first: int
    revised: int
    rate: int

    @property
    def bit(self):
        return 1 << (self.tick-1)

    def at(self, mask):
        return self.revised if mask & self.bit else self.first


def diagnostic_inputs(folder, witness):
    priced = sorted(sid for sid, row in witness.universe.items() if row["need_price"] == "YES")
    require(len(priced) == 19 and tuple(integer(witness.universe[sid]["correction_tick"], sid) for sid in priced)
            == tuple(range(1, 20)), "порядок 19 поправок")
    events = {sid: d for sid, d in witness.declarations.items() if d.event_type == "CASH"}
    require(events.keys() <= set(priced), "цены трех CASH")
    tickets = {}
    packet_fields = ("model", "security_id", "held", "change", "limit_cents")
    for row in rows(read_bytes(folder, "packets.csv"), "packets.csv", packet_fields):
        sid = row["security_id"]
        if sid in events:
            key = row["model"], sid
            held, change = (integer(row[k], f"{k} {key}") for k in ("held", "change"))
            limit = integer(row["limit_cents"], f"лимит {key}") if change else None
            require(held + change >= 0 and (not change or limit > 0), f"тикет {key}")
            tickets[key] = Ticket(held, change, limit)

    by_version = {}
    fields = ("session", "security_id", "version", "available_tick", "cents", "scope")
    for row in rows(read_bytes(folder, "versions.csv"), "versions.csv", fields):
        sid = row["security_id"]
        if sid not in events:
            continue
        version, tick, price = (integer(row[k], f"{k} {sid}") for k in ("version", "available_tick", "cents"))
        target_tick = integer(witness.universe[sid]["correction_tick"], sid)
        key = sid, version
        require(row["session"] == SESSION and row["scope"] == SCOPE and key not in by_version
                and (version, tick) in ((1, 0), (2, target_tick)) and price > 0, f"цена CASH {key}")
        by_version[key] = price
    require(len(by_version) == 2*len(events), "две сохраненные цены CASH")
    quotes = [
        EventQuote(sid, integer(witness.universe[sid]["correction_tick"], sid),
                   by_version[sid, 1], by_version[sid, 2], events[sid].rate)
        for sid in sorted(events)
    ]
    return tickets, quotes, len(priced)


def diagnostic_state(tickets, quotes, model, method, mask):
    result = []
    for quote in quotes:
        ticket = tickets.get((model, quote.sid), Ticket(0, 0, None))
        selected = quote.at(mask if method == "RESTATED" else 0)
        filled = ticket.fill(selected)
        correct = ticket.held * quote.rate
        error = filled * quote.rate
        result.append(dict(
            security_id=quote.sid, correction_tick=quote.tick, rate_micro=quote.rate,
            selected_trade_cents=selected, mark_cents=quote.at(mask),
            held_before=ticket.held, filled_signed=filled, held_after=ticket.held+filled,
            correct_earned_micro=correct, wrong_earned_micro=correct+error,
            error_earned_open_nav_micro=error,
        ))
    return result


def error_summary(items):
    return {f: sum(r[f] for r in items) for f in (
        "correct_earned_micro", "wrong_earned_micro", "error_earned_open_nav_micro",
    )}


def tick_tables(tickets, quotes, income, price_count):
    correct = {row["model"]: row["earned_micro"] for row in income if row["policy"] == "KEEP"}
    days, effects, contrasts = [], [], []
    for tick in range(price_count+1):
        mask = (1 << tick)-1
        errors = {}
        for method in METHODS:
            for model in MODELS:
                key = dict(scope=SCOPE, model=model, method=method, tick=tick)
                items = diagnostic_state(tickets, quotes, model, method, mask)
                summary = error_summary(items)
                require(summary["correct_earned_micro"] == correct[model], f"количество в API {model}")
                days.append(dict(**key, **summary))
                effects.extend(dict(**key, **r) for r in items)
                errors[model, method] = summary["error_earned_open_nav_micro"]
        for model in MODELS:
            contrasts.append(dict(
                scope=SCOPE, model=model, tick=tick, locked_error_micro=errors[model, "LOCKED"],
                restated_error_micro=errors[model, "RESTATED"],
                restated_minus_locked_micro=errors[model, "RESTATED"]-errors[model, "LOCKED"],
            ))
    return days, effects, contrasts


def ranking(values):
    groups = []
    for model in sorted(MODELS, key=lambda m: (-values[m], m)):
        if groups and values[groups[-1][0]] == values[model]:
            groups[-1].append(model)
        else:
            groups.append([model])
    return ">".join("=".join(group) for group in groups)


def mask_tables(tickets, quotes, price_count):
    states = {}
    for small in range(1 << len(quotes)):
        applied = tuple(q.sid for bit, q in enumerate(quotes) if small & (1 << bit))
        mask = sum(q.bit for bit, q in enumerate(quotes) if small & (1 << bit))
        states[mask] = (applied, {
            method: {
                model: error_summary(diagnostic_state(tickets, quotes, model, method, mask))
                for model in MODELS
            }
            for method in METHODS
        })

    def preference(mask):
        applied = states[mask][0]
        return len(applied), applied

    weight = 1 << (price_count-len(quotes))
    mask_rows, bounds, order_rows = [], [], []
    for method in METHODS:
        order_masks = defaultdict(list)
        correct_order = None
        for mask, (applied, cases) in states.items():
            summary = cases[method]
            true = {m: r["correct_earned_micro"] for m, r in summary.items()}
            wrong = {m: r["wrong_earned_micro"] for m, r in summary.items()}
            correct_order = ranking(true)
            order = ranking(wrong)
            order_masks[order].append(mask)
            mask_rows.append(dict(
                scope=SCOPE, method=method, mask=mask, corrections=" ".join(applied) or "EMPTY",
                represented_masks=weight, correct_order=correct_order, wrong_order=order,
                **{f"{m}_wrong_earned_micro": wrong[m] for m in MODELS},
                **{f"{m}_error_micro": wrong[m]-true[m] for m in MODELS},
            ))
        for order, matched in sorted(order_masks.items()):
            representative = min(matched, key=preference)
            order_rows.append(dict(
                scope=SCOPE, method=method, correct_order=correct_order, wrong_order=order,
                full_masks=len(matched)*weight, example_mask=representative,
                example_corrected_security_ids=" ".join(states[representative][0]) or "EMPTY",
            ))

    for measure in ("ERROR", "RESTATED_MINUS_LOCKED"):
        case_methods = METHODS if measure == "ERROR" else ("RESTATED",)
        for method in case_methods:
            for left, right in PAIRS:
                def pair_error(cases, scheme):
                    return (cases[scheme][left]["error_earned_open_nav_micro"]
                            - cases[scheme][right]["error_earned_open_nav_micro"])

                values = {
                    mask: pair_error(cases, method) - (pair_error(cases, "LOCKED") if measure == "RESTATED_MINUS_LOCKED" else 0)
                    for mask, (_, cases) in states.items()
                }
                lo = min(values, key=lambda mask: (values[mask], *preference(mask)))
                hi = min(values, key=lambda mask: (-values[mask], *preference(mask)))
                bounds.append(dict(
                    scope=SCOPE, method=method, measure=measure, pair=f"{left}-{right}", covered_masks=weight*len(states),
                    min_micro=values[lo], min_mask=lo, min_security_ids=" ".join(states[lo][0]) or "EMPTY",
                    max_micro=values[hi], max_mask=hi, max_security_ids=" ".join(states[hi][0]) or "EMPTY",
                ))
    return mask_rows, bounds, order_rows


def write_csv(path, records):
    path.write_bytes(encode_csv(list(records[0]), records))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    verify_inputs(args.root)
    folder = args.root / R54
    witness = load_certificate(folder)
    income, journal, strict = income_tables(folder)
    omissions = missing_declarations(folder, witness, journal)
    tickets, quotes, price_count = diagnostic_inputs(folder, witness)
    ticks, effects, contrasts = tick_tables(tickets, quotes, income, price_count)
    masks, bounds, orders = mask_tables(tickets, quotes, price_count)
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, records in (
        ("income", income), ("postings", journal), ("strict", strict), ("omissions", omissions),
        ("accrual_errors", ticks), ("event_errors", effects), ("method_diffs", contrasts),
        ("masks", masks), ("bounds", bounds), ("orders", orders),
    ):
        write_csv(args.output / f"{name}.csv", records)
    status = dict(
        scope=SCOPE, base_sha=BASE_SHA, session=SESSION, data_version="TEST_V1", completeness="FIXTURE_ONLY",
        certified_members=len(witness.universe), real_transition="STOP", real_submission="STOP", STRICT="STOP",
        S09_M2="STOP", annual_slots_not_granted=72, market_completeness="UNKNOWN", actual_price="UNKNOWN",
        actual_availability="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
    )
    (args.output / "status.json").write_text(json.dumps(status, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
