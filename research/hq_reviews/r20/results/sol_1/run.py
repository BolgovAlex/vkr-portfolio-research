"""Подать целые количества на сохраненном состоянии R20"""

import argparse
import csv
from datetime import date
from fractions import Fraction
from itertools import groupby
from math import ceil, floor
from pathlib import Path
import sys
from typing import NamedTuple


STATE_KEY = ("model", "signal")
ISSUE_KEY = (*STATE_KEY, "security_id")
INSTRUMENTS = "instruments.csv"
BALANCES = "balances.csv"
TARGETS = "expected_targets.csv"
OUTPUT = "expected_orders.csv"
OUTPUT_COLUMNS = (*ISSUE_KEY, "control_raw_signed", "published_control_sent_signed",
                  "published_control_limit_usd")
FEE_FACTOR = Fraction(10003, 10000)


class ContractError(ValueError):
    pass


class RawOrder(NamedTuple):
    key: tuple[str, str, str]
    shares: int
    limit_cents: int


def require(condition, where, reason):
    if not condition:
        raise ContractError(f"STOP {where}: {reason}")


def read_table(directory, name, key_fields, value_fields):
    rows = {}
    with (directory / name).open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            require(next(reader, None) == [*key_fields, *value_fields], name, "неверный заголовок")
            for record in reader:
                key = tuple(record[:len(key_fields)])
                where = f"{name} {key}, строка {reader.line_num}"
                require(len(record) == len(key_fields) + len(value_fields), where, "число полей")
                require(all(part and part == part.strip() for part in key), where, "пустое или неверное поле ключа")
                try:
                    signal = date.fromisoformat(key[1])
                except ValueError:
                    raise ContractError(f"STOP {where}: дата сигнала должна быть ISO") from None
                require(signal.isoformat() == key[1], where, "дата сигнала должна быть ISO")
                require(key not in rows, where, "повтор ключа")
                rows[key] = tuple(record[len(key_fields):])
        except (csv.Error, UnicodeError) as err:
            raise ContractError(f"STOP {name}, строка {reader.line_num}: {err}") from None
    return rows


def chronology(key):
    return key[1], key[0], key[2:]


def require_same_keys(expected, seen, name):
    difference = expected ^ seen
    if difference:
        key = min(difference, key=chronology)
        reason = "отсутствует ключ" if key not in seen else "лишний ключ"
        raise ContractError(f"STOP {name} {key}: {reason}")


def number(value, where, field):
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        raise ContractError(f"STOP {where}: {field} требует точное число") from None


def whole_position(value, where, field):
    exact = number(value, where, field)
    require(exact >= 0 and exact.denominator == 1, where, f"{field} требует целое неотрицательное количество")
    return exact.numerator


def raw_order(key, instrument, target):
    source = f"{INSTRUMENTS} {key}"
    held = whole_position(instrument[0], source, "held_shares")
    mark = number(instrument[1], source, "mark_usd")
    require(mark > 0, source, "mark_usd должна быть положительной")

    status, quantity = target
    source = f"{TARGETS} {key}"
    if status == "UNKNOWN":
        raise ContractError(f"UNKNOWN {source}: целое количество не доказано")
    require(status in ("HOLD", "CELL"), source, "ожидается HOLD, CELL или UNKNOWN")
    goal = whole_position(quantity, source, "target_shares")
    require(status != "HOLD" or held > 0 and goal == held, source, "HOLD требует неизменную положительную позицию")
    raw = goal - held
    if raw > 0:
        cents = floor(105 * mark)
        require(cents > 0, source, "лимит покупки должен быть положительным")
    else:
        cents = ceil(95 * mark) if raw < 0 else 0
    return RawOrder(key, raw, cents)


def submit_packet(state, orders, available):
    raw_cents = sum(order.shares * order.limit_cents for order in orders if order.shares > 0)
    reserve = raw_cents * FEE_FACTOR / 100
    scale = min(1, available / reserve) if reserve else 1
    rows = []
    sent_cents = 0
    for order in orders:
        sent = floor(order.shares * scale) if order.shares > 0 else order.shares
        if sent > 0:
            sent_cents += sent * order.limit_cents
        limit = f"{order.limit_cents // 100}.{order.limit_cents % 100:02d}" if sent else ""
        rows.append((*order.key, order.shares, sent, limit))
    require(sent_cents * FEE_FACTOR / 100 <= available, state, "резерв поданных покупок выше settled_usd")
    return rows


def calculate(source):
    instruments = read_table(source, INSTRUMENTS, ISSUE_KEY, ("held_shares", "mark_usd"))
    targets = read_table(source, TARGETS, ISSUE_KEY, ("rule_status", "target_shares"))
    balances = read_table(source, BALANCES, STATE_KEY, ("nav_usd", "settled_usd"))
    require(instruments, INSTRUMENTS, "нет строк")
    require_same_keys(instruments.keys(), targets.keys(), TARGETS)
    require_same_keys({key[:2] for key in instruments}, balances.keys(), BALANCES)

    rows = []
    keys = sorted(instruments, key=chronology)
    for state, issues in groupby(keys, key=lambda key: key[:2]):
        where = f"{BALANCES} {state}"
        available = number(balances[state][1], where, "settled_usd")
        require(available >= 0, where, "settled_usd должна быть неотрицательной")
        orders = [raw_order(key, instruments[key], targets[key]) for key in issues]
        rows.extend(submit_packet(state, orders, available))
    return rows


def write_orders(directory, rows):
    directory.mkdir()
    temporary = directory / (OUTPUT + ".tmp")
    with temporary.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(OUTPUT_COLUMNS)
        writer.writerows(rows)
    temporary.rename(directory / OUTPUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        orders = calculate(args.input)
        write_orders(args.output, orders)
    except ContractError as err:
        print(err, file=sys.stderr)
        return 1
    except OSError as err:
        print(f"STOP {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
