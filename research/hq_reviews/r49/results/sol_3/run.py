"""Учет прав по искусственным сессиям R49."""

import argparse
import csv
import hashlib
import json
from itertools import product
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "85a38b107b2eba2fea62cbff3679c4431ed77dd6"
HERE = Path(__file__).resolve().parent
SCOPE = "SYNTHETIC_ONLY"
MODELS = ("H", "B", "M")
PAIRS = (("H", "B"), ("H", "M"), ("B", "M"))
DAYS = range(5)
# Опись из seed нужна для проверки пропусков даже при нулевом счетчике событий
EVENT_KEYS = frozenset("""
CUSIP.00206R102 CUSIP.023608102 CUSIP.025537101 CUSIP.209115104
CUSIP.233331107 CUSIP.25746U109 CUSIP.26441C204 CUSIP.29364G103
CUSIP.337932107 CUSIP.478160104 CUSIP.494368103 CUSIP.539830109
CUSIP.580135101 CUSIP.61174X109 CUSIP.65473P105 CUSIP.704326107
CUSIP.713448108 CUSIP.74834L100 CUSIP.760759100 CUSIP.871829107
CUSIP.92343V104 CUSIP.92345Y106 CUSIP.931142103 CUSIP.94106L109
""".split())


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def field(record, key, label):
    require(isinstance(record, dict) and key in record, f"отсутствует {label}.{key}")
    return record[key]


def nonnegative(value, key):
    require(type(value) is int and value >= 0, f"ожидается целое неотрицательное: {key}")
    return value


def text_key(value, key):
    require(isinstance(value, str) and value.strip(), f"отсутствует идентификатор: {key}")
    return value


def due_at(value, t, key):
    require(value is None or (type(value) is int and t <= value < len(DAYS)), f"срок {key} на D{t}")
    return value


def eligible_quantity(book, before, sid):
    positions = field(book, "positions", "book")
    require(isinstance(positions, dict) and isinstance(before, dict), f"позиции для {sid}")
    if sid in positions:
        return nonnegative(field(before, sid, "before"), f"before.{sid}")
    outside_zero = book.get("outside_zero", {})
    require(
        isinstance(outside_zero, dict) and sid not in before and sid in outside_zero
        and type(outside_zero[sid]) is int and outside_zero[sid] == 0,
        f"UNKNOWN количество {sid} вне positions",
    )
    return 0


def total(rights_list):
    return sum(right["amount"] for right in rights_list)


def rights(book, opened, before, day, mode):
    if mode == "STRICT":
        return {"status": "STOP", "reason": "FE_NONSESSION"}
    require(mode == "NEXT_CLOSE", f"режим прав {mode}")
    require(field(day, "scope", "day") == SCOPE, "day.scope")
    t = field(day, "t", "day")
    require(type(t) is int and t in DAYS, f"day.t={t}")
    coverage = field(day, "coverage", "day")
    ex = field(day, "ex", "day")
    require(isinstance(coverage, dict) and isinstance(ex, dict), f"UNKNOWN coverage или ex D{t}")
    missing = EVENT_KEYS - coverage.keys()
    unexpected = (coverage.keys() | ex.keys()) - EVENT_KEYS
    require(not missing and not unexpected, f"UNKNOWN охват D{t}, пропуски {sorted(missing)}, лишние {sorted(unexpected)}")
    for sid, event_count in coverage.items():
        nonnegative(event_count, f"coverage.{sid}")
        require(event_count == int(sid in ex), f"UNKNOWN coverage/ex D{t} {sid}: {event_count}")

    require(isinstance(opened, list), "opened")
    pending = {}
    for raw in opened:
        sid = text_key(field(raw, "sid", "opened"), "opened.sid")
        origin = text_key(field(raw, "origin", sid), f"{sid}.origin")
        key = sid, origin
        require(key not in pending, f"повтор права {key}")
        pending[key] = dict(
            sid=sid, origin=origin,
            amount=nonnegative(field(raw, "amount", key), key),
            due=due_at(field(raw, "due", key), t, key),
        )

    created = []
    for sid, event in sorted(ex.items()):
        origin = text_key(field(event, "origin", sid), f"{sid}.origin")
        key = sid, origin
        require(key not in pending, f"повтор права {key}")
        quantity = eligible_quantity(book, before, sid)
        rate = nonnegative(field(event, "rate", key), key)
        claim = dict(sid=sid, origin=origin, amount=quantity * rate, due=due_at(field(event, "due", key), t, key))
        created.append(claim)
        pending[key] = claim

    paid, still_open = [], []
    for key in sorted(pending):
        claim = pending[key]
        if claim["due"] == t:
            paid.append(claim.copy())
        else:
            still_open.append(claim.copy())
    return dict(
        scope=SCOPE, status="OK", grant=total(created), pay=total(paid),
        created=created, paid=paid, opened=still_open,
    )


class Cohort(NamedTuple):
    sid: str
    origin: str
    amount: int
    due: int | None
    birth: int
    eligible: int | None
    rate: int | None


def load_inputs(root):
    contents = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        try:
            data = (root / relative).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {relative}") from error
        require(hashlib.sha256(data).hexdigest() == expected, f"хеш входа {relative}")
        contents[Path(relative).name] = data
    seed, tape, examples = (json.loads(contents[f"{name}.json"]) for name in ("seed", "tape", "examples"))
    require(seed["scope"] == SCOPE and set(seed["event_keys"]) == EVENT_KEYS, "охват seed")
    require(set(seed["books"]) == set(MODELS) and tape.keys() == examples.keys() and len(tape) == 5, "сетка R49")
    return seed, tape, examples


def statistics(label, claims):
    return {
        f"{label}_count": len(claims),
        f"{label}_zero_count": sum(claim["amount"] == 0 for claim in claims),
        f"{label}_amount_micro": total(claims),
        f"{label}_next_due": min((claim["due"] for claim in claims if claim["due"] is not None), default=None),
    }


def apply_examples(seed, tape, examples):
    events, balances, cohorts_by_chain = [], [], {}
    for case, days in sorted(tape.items()):
        require(len(days) == len(DAYS) and examples[case].keys() == seed["books"].keys(), f"сетка {case}")
        for model in MODELS:
            book = seed["books"][model]
            example = examples[case][model]
            held = {sid: position["held"] for sid, position in book["positions"].items()}
            after = example["after"]
            require(
                example["scope"] == SCOPE and after.keys() == held.keys()
                and example["fills"].keys() <= held.keys()
                and all(quantity + example["fills"].get(sid, 0) == after[sid] for sid, quantity in held.items()),
                f"позиции примера {case} {model}",
            )
            opened = book["rights"]
            cohorts = [Cohort(**claim, birth=-1, eligible=None, rate=None) for claim in opened]
            for t, day in enumerate(days):
                key = dict(scope=SCOPE, case=case, model=model, t=t)
                require(day["case"] == case and day["t"] == t, f"лента {case} D{t}")
                before = held if t == 0 else after
                reply = rights(book, opened, before, day, "NEXT_CLOSE")
                created, paid, after_close = (reply[name] for name in ("created", "paid", "opened"))
                require(
                    (reply["grant"], reply["pay"]) == (example["grant"][t], example["pay"][t]),
                    f"сверка грантов и выплат {case} {model} D{t}",
                )
                require(total(opened) + total(created) == total(paid) + total(after_close), f"баланс {case} {model} D{t}")
                phases = (("SEED", opened if t == 0 else []), ("CREATED", created), ("PAID", paid))
                for phase, rows in phases:
                    events.extend(
                        dict(**key, phase=phase, sid=claim["sid"], origin=claim["origin"],
                             amount_micro=claim["amount"], due=claim["due"])
                        for claim in rows
                    )
                cohorts.extend(
                    Cohort(**claim, birth=t, eligible=eligible_quantity(book, before, claim["sid"]),
                           rate=day["ex"][claim["sid"]]["rate"])
                    for claim in created
                )
                balances.append(dict(
                    **key, **statistics("opening", opened), **statistics("pre_payment", opened + created),
                    **statistics("created", created), **statistics("paid", paid), **statistics("closing", after_close),
                ))
                opened = after_close
            cohorts_by_chain[case, model] = cohorts
    return events, balances, cohorts_by_chain


def entitlement_kind(claim, fill):
    if claim.birth < 0:
        return "OLD_AFTER_SALE" if fill < 0 else "OLD"
    if claim.eligible == 0:
        return "NO_POSITION"
    if claim.birth == 0 and fill < 0:
        return "NEW_ON_SALE_DAY"
    if claim.birth == 1 and fill > 0:
        return "AFTER_PREVIOUS_BUY"
    return "NEW_ON_HOLDING"


def entitlement_tables(cohorts_by_chain, seed, examples):
    rows, sold = [], []
    for (case, model), cohorts in cohorts_by_chain.items():
        positions = seed["books"][model]["positions"]
        example = examples[case][model]
        chain = dict(scope=SCOPE, case=case, model=model)
        for claim in sorted(cohorts, key=lambda row: (row.sid, row.origin)):
            holding = positions.get(claim.sid)
            fill = example["fills"].get(claim.sid, 0)
            rows.append(dict(
                **chain, t=max(0, claim.birth), sid=claim.sid, origin=claim.origin, kind=entitlement_kind(claim, fill),
                seeded=claim.birth < 0, amount_micro=claim.amount, due=claim.due, ex_shares=claim.eligible,
                rate_micro=claim.rate, held_d0=holding["held"] if holding else None,
                fill_d0=fill, after_d0=example["after"].get(claim.sid),
                exit_flag=holding["exit"] if holding else None,
            ))
        old = [c for c in cohorts if c.birth < 0 and example["fills"].get(c.sid, 0) < 0]
        new = [c for c in cohorts if c.birth == 0 and example["fills"].get(c.sid, 0) < 0]
        sale = old + new
        sold.append(dict(
            **chain, t=0, old_count=len(old), old_amount_micro=sum(c.amount for c in old),
            new_count=len(new), new_amount_micro=sum(c.amount for c in new),
            paid_on_sale_close_micro=sum(c.amount for c in sale if c.due == 0),
            left_open_on_sale_close_micro=sum(c.amount for c in sale if c.due != 0),
        ))
    return rows, sold


def incorrect_cohorts(cohorts, positions, after):
    return {
        "GRANT_AFTER_TRADE": [
            c if c.birth < 0 else c._replace(amount=c.rate * after.get(c.sid, 0)) for c in cohorts
        ],
        "DROP_EXCLUDED": [c for c in cohorts if c.sid in positions and not positions[c.sid]["exit"]],
        "DROP_NO_HOLDING": [c for c in cohorts if after.get(c.sid, 0) > 0],
        "DROP_ZERO_AMOUNT": [c for c in cohorts if c.amount != 0],
    }


def cohort_state(cohorts, t):
    outstanding = [c for c in cohorts if c.birth <= t and (c.due is None or t < c.due)]
    paid = [c for c in cohorts if c.due == t]
    received_before = sum(c.amount for c in cohorts if c.due is not None and c.due < t)
    paid_today = sum(c.amount for c in paid)
    created = [c for c in cohorts if c.birth == t]
    open_amount = sum(c.amount for c in outstanding)
    return dict(
        grant_micro=sum(c.amount for c in created), grant_count=len(created),
        payment_micro=paid_today, paid_count=len(paid),
        opening_cash_micro=received_before, closing_cash_micro=received_before + paid_today,
        open_rights_micro=open_amount, open_count=len(outstanding),
        open_zero_count=sum(c.amount == 0 for c in outstanding),
        nav_micro=received_before + paid_today + open_amount,
    )


def measure_errors(cohorts_by_chain, seed, examples):
    rows = []
    for (case, model), cohorts in cohorts_by_chain.items():
        positions = seed["books"][model]["positions"]
        after = examples[case][model]["after"]
        alternatives = incorrect_cohorts(cohorts, positions, after)
        for t in DAYS:
            correct = cohort_state(cohorts, t)
            for name, alternate in alternatives.items():
                wrong = cohort_state(alternate, t)
                deltas = {f"delta_{field}": wrong[field] - correct[field] for field in correct}
                rows.append(dict(scope=SCOPE, case=case, model=model, t=t, faulty_rule=name, **deltas))
    return rows


class Payment(NamedTuple):
    due: int
    sid: str
    origin: str
    amounts: tuple


def payment_keys(cohorts_by_chain, case):
    by_model = [
        {(c.due, c.sid, c.origin): c.amount for c in cohorts_by_chain[case, model] if c.due is not None}
        for model in MODELS
    ]
    require(all(keys.keys() == by_model[0].keys() for keys in by_model), f"общие платежные ключи {case}")
    return [
        Payment(*key, tuple(amounts[key] for amounts in by_model))
        for key in sorted(by_model[0])
    ]


def delayed_due(due, option):
    if option == "K":
        return due
    if option == "N" and due + 1 in DAYS:
        return due + 1
    return None


def opening_amount(payments, profile, opening):
    amounts = [0] * len(MODELS)
    for event, option in zip(payments, profile):
        due = delayed_due(event.due, option)
        # Платеж закрытия включается в ресурс следующего открытия
        if due is not None and due < opening:
            amounts = [current + event_amount for current, event_amount in zip(amounts, event.amounts)]
    return tuple(amounts)


def delay_bounds(cohorts_by_chain, calendars):
    bounds, keys = [], []
    cases = sorted({case for case, _ in cohorts_by_chain})
    comparisons = [(model, None) for model in MODELS] + list(PAIRS)
    calendar_label = "|".join(sorted(calendars))
    for case in cases:
        payments = payment_keys(cohorts_by_chain, case)
        plan = "K" * len(payments)
        profiles = tuple("".join(codes) for codes in product("KNW", repeat=len(payments)))
        for index, event in enumerate(payments, start=1):
            keys.extend(
                dict(scope=SCOPE, case=case, model=model, t=event.due, position=index,
                     sid=event.sid, origin=event.origin, amount_micro=amount)
                for model, amount in zip(MODELS, event.amounts)
            )
        for t in DAYS:
            baseline = opening_amount(payments, plan, t)
            by_profile = {}
            for profile in profiles:
                alternative = opening_amount(payments, profile, t)
                by_profile[profile] = tuple(base - actual for base, actual in zip(baseline, alternative))
            for left, right in comparisons:
                li = MODELS.index(left)
                ri = MODELS.index(right) if right else None
                scored = [
                    (loss[li] - (loss[ri] if right else 0), len(profile) - profile.count("K"), profile)
                    for profile, loss in by_profile.items()
                ]
                low = min(scored)
                high = min(scored, key=lambda score: (-score[0], score[1], score[2]))
                bounds.append(dict(
                    scope=SCOPE, case=case, model=left if not right else None, t=t, calendars=calendar_label,
                    pair=f"{left}-{right}" if right else None, profiles=len(profiles),
                    min_lost_available_micro=low[0], min_delays=low[1], min_profile=low[2],
                    max_lost_available_micro=high[0], max_delays=high[1], max_profile=high[2],
                ))
    return bounds, keys


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    seed, tape, examples = load_inputs(args.root)
    events, balances, cohorts = apply_examples(seed, tape, examples)
    entitlements, sales = entitlement_tables(cohorts, seed, examples)
    errors = measure_errors(cohorts, seed, examples)
    bounds, keys = delay_bounds(cohorts, seed["settlement_days"])
    results = {
        "events": events, "balances": balances, "entitlements": entitlements,
        "sold_rights": sales, "errors": errors, "delay_bounds": bounds, "delay_keys": keys,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in results.items():
        write_csv(args.output / f"{name}.csv", rows)
    status = dict(
        **rights(None, None, None, None, "STRICT"),
        base_sha=BASE_SHA, scope=SCOPE, models=list(MODELS), submission=seed["submission"],
        market=seed["market"], event_coverage_market="UNKNOWN", actual_cash_credit="UNKNOWN",
        actual_cash_spendability="UNKNOWN",
    )
    (args.output / "strict.json").write_text(json.dumps(status, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
