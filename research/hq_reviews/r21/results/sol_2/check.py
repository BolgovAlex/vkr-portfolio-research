#!/usr/bin/env python3
"""После расчета сверить подачи, денежный счет, позиции и открытые права"""

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare import (
    ASSIGNMENT, COST, CUTOFF, EVENT_KEY, EVENTS, FILLS, PLAN, R20, RULES, SIGNALS, SNAPSHOT, TRADE_KEY,
    Failure, csv_rows, diagnostic, fail, iso_day, load_lock, market_index, pin_bytes, planned_dates,
    table_index, write_csv,
)


BOOKS = ("H", "B", "M")
DAILY_KEY = ("book", "date")
DAY_AMOUNTS = ("archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
               "archive_equity_usd", "archive_nav_usd")
DAILY = (*DAILY_KEY, *DAY_AMOUNTS)
STATE_KEY = ("model", "signal")
STATE_AMOUNTS = ("nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
STATE = (*STATE_KEY, *STATE_AMOUNTS)
HOLDING_KEY = (*STATE_KEY, "security_id")
HOLDINGS = (*HOLDING_KEY, "held_shares", "mark_usd")
RIGHT_KEY = (*HOLDING_KEY, "origin")
RIGHTS = (*RIGHT_KEY, "amount_usd")
PROOF = (*RIGHT_KEY, "scheduled_date", "amount_usd")
ORDERS = (*TRADE_KEY, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
BALANCES = (*STATE_KEY, "nav_usd", "settled_usd")
CALENDAR = ("date",)
POSTED = "dividend_entitlement"
PAID = "dividend_payment"


def reject_calculation_diagnostic(out):
    path = out / "diagnostic.json"
    if not path.exists():
        return
    try:
        record = json.loads(path.read_bytes())
    except (ValueError, OSError):
        fail(path.name, "не удалось прочитать диагностику отклоненного расчета")
    status = record.get("status") if isinstance(record, dict) else None
    if status not in ("STOP", "UNKNOWN"):
        fail(path.name, "не совпадает формат диагностики отклоненного расчета")
    fields = {"source", "key", "reason"}
    if "diagnostics" not in record and fields <= record.keys():
        error = Failure(status, record["source"], record["key"], record["reason"])
        error.details.update(record)
        raise error
    issues = record.get("diagnostics")
    if not isinstance(issues, list):
        fail(path.name, "не совпадает формат диагностики отклоненного расчета")
    for issue in issues:
        if isinstance(issue, dict) and issue.get("status") == status and fields <= issue.keys():
            error = Failure(status, issue["source"], issue["key"], issue["reason"])
            error.details["diagnostics"] = issues
            if "rows_retained" in record:
                error.details["rows_retained"] = record["rows_retained"]
            raise error
    fail(path.name, "в диагностике нет записи с итоговым статусом")


def input_rows(path, fields):
    try:
        payload = path.read_bytes()
    except FileNotFoundError:
        fail(path.name, "нет проверяемого файла", status="UNKNOWN")
    return csv_rows(payload, fields, path.name)


def input_alias(folder, names):
    present = [folder / name for name in names if (folder / name).is_file()]
    if not present:
        fail(names[0], "нет проверяемого входа или его замены", status="UNKNOWN")
    if len(present) > 1:
        fail(names[0], "одновременно переданы исходный вход и его замена")
    return present[0]


def ordered_index(path, fields, key):
    return table_index(input_rows(path, fields), key, path.name)


def equal_keys(expected, observed, fields, source):
    if expected.keys() != observed.keys():
        key = min(expected.keys() ^ observed.keys())
        reason = "нет ожидаемого ключа" if key in expected else "лишний ключ"
        fail(source, reason, dict(zip(fields, key)))


def number(row, field, source, key):
    value = row[field]
    if value in ("", "UNKNOWN"):
        fail(source, "отсутствует число", {**key, "field": field}, status="UNKNOWN")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        fail(source, "нужна точная десятичная запись или дробь", {**key, "field": field})


def compare_values(expected, observed, fields, key, source):
    for field in fields:
        left = number(expected, field, source, key)
        right = number(observed, field, source, key)
        if right != left:
            fail(source, "не совпадает точное значение", {**key, "field": field, "expected": str(left),
                                                          "observed": str(right)})


def reference(lock, manifest, name, fields):
    path = f"{R20}/prefix/{name}"
    pin = lock["checks"][name]
    record = manifest.get((name,))
    if record is None or pin["sha256"] != record["sha256"]:
        fail(name, "хеш эталона не совпадает с описью")
    rows = csv_rows(pin_bytes(pin, SNAPSHOT, path), fields, name)
    if len(rows) != int(record["rows_or_top_keys"]):
        fail(name, "число строк эталона не совпадает с описью")
    return rows


def verify_orders(folder, orders, end):
    source = "archive_orders.csv"
    expected = table_index((row for row in orders if row["execution"] <= end), TRADE_KEY, source)
    fills = ordered_index(input_alias(folder, ("archive_fills.csv", "fills.csv")), FILLS, TRADE_KEY)
    costs = ordered_index(folder / "expected_cost.csv", COST, TRADE_KEY)
    for key in sorted(expected.keys() | fills.keys() | costs.keys()):
        detail = dict(zip(TRADE_KEY, key))
        if key not in expected:
            fail(source, "нет архивной подачи для исполнения или комиссии", detail)
        if key not in fills or key not in costs:
            missing = [name for name, table in (("fill", fills), ("cost", costs)) if key not in table]
            fail(source, "архивная подача без зависимой строки", {**detail, "missing": missing})
        fill = number(fills[key], "archived_fill", "fills", detail)
        submitted = number(expected[key], "signed_order", source, detail)
        if fill.denominator != 1 or fill != submitted:
            fail(source, "исполненное количество не совпадает с архивной подачей", detail)
        price = number(fills[key], "fill_price_usd", "fills", detail)
        fee = number(costs[key], "commission_usd", "expected_cost.csv", detail)
        if price <= 0 or fee != abs(fill) * price * Fraction(3, 10_000):
            fail(source, "стоимость исполнения не соответствует архивному правилу", detail)
    return expected


def verify_plans(folder, lock, end):
    source = "planned_dates.csv"
    key_fields = ("origin", "security_id")
    path = RULES["market_index"]
    manifest = market_index(pin_bytes(lock["rules"]["market_index"], ASSIGNMENT, path))
    expected = table_index(planned_dates(lock, manifest, end), key_fields, source)
    actual = ordered_index(folder / source, PLAN, key_fields)
    equal_keys(expected, actual, key_fields, source)
    for key in sorted(expected):
        wanted = expected[key]["scheduled_date"]
        got = actual[key]["scheduled_date"]
        if got != wanted:
            fail(source, "срок выплаты не совпадает с закрепленным планом",
                 {**dict(zip(key_fields, key)), "expected": wanted, "observed": got})
    return actual


def proof_rights(folder, observed, plans):
    source = input_alias(folder, ("all_events.csv", "events.csv"))
    events = table_index(input_rows(source, EVENTS), EVENT_KEY, source.name)
    expected = {}
    for signal in SIGNALS:
        open_at_signal = {}
        for key, row in sorted(events.items()):
            model, day, sid, kind, origin = key
            if day > signal:
                continue
            detail = dict(zip(EVENT_KEY, key))
            right = model, signal, sid, origin
            amount = number(row, "amount_usd", source.name, detail)
            if kind == POSTED and day == origin and amount >= 0:
                open_at_signal[right] = amount
            elif kind == PAID and open_at_signal.get(right) == amount:
                del open_at_signal[right]
            else:
                fail(source.name, "проводка не подтверждает открытое право", detail)
        expected.update(open_at_signal)

    equal_keys(expected, observed, RIGHT_KEY, "open_rights.csv")
    proof = []
    for right in sorted(expected):
        model, signal, sid, origin = right
        key = dict(zip(RIGHT_KEY, right))
        amount = observed[right]["amount_usd"]
        if number(observed[right], "amount_usd", "open_rights.csv", key) != expected[right]:
            fail("open_rights.csv", "остаток права не совпадает с событиями до сигнала", key)
        plan = plans.get((origin, sid))
        if plan is None:
            fail("planned_dates.csv", "срок выплаты не подтвержден на сигнале", key, status="UNKNOWN")
        scheduled = iso_day(plan["scheduled_date"], "planned_dates.csv", "scheduled_date")
        if scheduled < origin:
            fail("planned_dates.csv", "срок выплаты предшествует возникновению права", key)
        proof.append(dict(model=model, signal=signal, security_id=sid, origin=origin,
                          scheduled_date=scheduled, amount_usd=amount))
    return proof


def check(folder, out, proof_path):
    reject_calculation_diagnostic(out)
    for name in ("expected_daily.csv", "state.csv", "holdings.csv", "open_rights.csv"):
        if not (out / name).is_file():
            fail(name, "сначала требуется выход расчета", status="UNKNOWN")
    calendar = list(ordered_index(folder / "calendar.csv", CALENDAR, CALENDAR))
    dates = sorted(iso_day(key[0], "calendar.csv", "date") for key in calendar)
    if not dates or dates[-1] not in CUTOFF.values():
        fail("calendar.csv", "неизвестный горизонт", {"last": dates[-1] if dates else None})
    end = dates[-1]

    lock = load_lock()
    manifest_path = RULES["r20_index"]
    manifest_rows = csv_rows(pin_bytes(lock["rules"]["r20_index"], ASSIGNMENT, manifest_path),
                             ("path", "rows_or_top_keys", "sha256"), manifest_path)
    manifest = table_index(manifest_rows, ("path",), manifest_path)
    orders = verify_orders(folder, reference(lock, manifest, "archive_orders.csv", ORDERS), end)
    ds = "expected_daily.csv"
    daily = ordered_index(out / ds, DAILY, DAILY_KEY)
    daily_ref = table_index((row for row in reference(lock, manifest, ds, DAILY) if row["date"] <= end),
                            DAILY_KEY, ds)
    equal_keys(daily_ref, {(model, day): None for model in BOOKS for day in dates}, DAILY_KEY, "calendar.csv")
    equal_keys(daily_ref, daily, DAILY_KEY, ds)
    for key in sorted(daily_ref):
        compare_values(daily_ref[key], daily[key], DAY_AMOUNTS, dict(zip(DAILY_KEY, key)), ds)

    states = ordered_index(out / "state.csv", STATE, STATE_KEY)
    balances = table_index(reference(lock, manifest, "balances.csv", BALANCES), STATE_KEY, "balances.csv")
    equal_keys(balances, states, STATE_KEY, "state.csv")
    for key in sorted(balances):
        detail = dict(zip(STATE_KEY, key))
        compare_values(balances[key], states[key], ("nav_usd", "settled_usd"), detail, "balances.csv")
        expected = {name: daily_ref[key][f"archive_{name}"] for name in STATE_AMOUNTS}
        compare_values(expected, states[key], STATE_AMOUNTS, detail, "state.csv")

    holdings = ordered_index(out / "holdings.csv", HOLDINGS, HOLDING_KEY)
    instruments = table_index(reference(lock, manifest, "instruments.csv", HOLDINGS), HOLDING_KEY, "instruments.csv")
    equal_keys(instruments, holdings, HOLDING_KEY, "holdings.csv")
    for key in sorted(instruments):
        compare_values(instruments[key], holdings[key], ("held_shares", "mark_usd"),
                       dict(zip(HOLDING_KEY, key)), "holdings.csv")
    for key, order in orders.items():
        model, signal, _, sid = key
        detail = dict(zip(TRADE_KEY, key))
        position = holdings.get((model, signal, sid))
        if position is None or (number(position, "held_shares", "holdings.csv", detail)
                                != number(order, "held_at_signal", "archive_orders.csv", detail)):
            fail("archive_orders.csv", "позиция на сигнале не совпадает с архивной подачей", detail)

    rights = ordered_index(out / "open_rights.csv", RIGHTS, RIGHT_KEY)
    proof = proof_rights(folder, rights, verify_plans(folder, lock, end))
    for key in states:
        detail = dict(zip(STATE_KEY, key))
        total = sum((number(row, "amount_usd", "open_rights.csv", dict(zip(RIGHT_KEY, right)))
                     for right, row in rights.items() if right[:2] == key), Fraction(0))
        if total != number(states[key], "rights_usd", "state.csv", detail):
            fail("open_rights.csv", "сумма открытых прав не совпадает с состоянием", detail)
    if proof_path is not None:
        write_csv(proof_path, PROOF, proof)
    return len(orders), len(daily), len(states), len(holdings), len(proof)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--proof", type=Path)
    args = parser.parse_args()
    try:
        orders, daily, states, holdings, rights = check(args.input, args.output, args.proof)
    except (Failure, OSError, ValueError, KeyError) as exc:
        return diagnostic(exc)
    print(f"PASS archive_orders={orders}, daily={daily}, money={daily * len(DAY_AMOUNTS)}, "
          f"state={states}, holdings={holdings}, open_rights={rights}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
