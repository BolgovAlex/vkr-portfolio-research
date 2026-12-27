"""Искусственные счета без исходов рынка"""

import csv

from adapter import BOOKS, MICRO_PER_CENT, MICRO_PER_USD, SCHEMAS, calendar


def write_table(folder, table, rows):
    with (folder / f"{table}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, SCHEMAS[table], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def illustrative_year(folder):
    schedule = calendar()
    dates = schedule.dates
    executions = list(schedule.first.values())
    swap = dates.index(executions[1])
    last_trade = dates.index(executions[-1])
    tables = {name: [] for name in SCHEMAS}
    for model, x_units in zip(BOOKS, (5, 10, 8), strict=True):
        cash, pending, rights = 1_000 * MICRO_PER_USD, 0, 0
        for index, today in enumerate(dates):
            signal = schedule.signal.get(today)
            marker = dict(model=model, date=today)
            orders, events = [], []
            x_close = 1_000 if index == 1 else 900 if index == 2 else 1_200 if index >= swap else 950
            y_close = 500 + index - swap
            if index == 1:
                orders.extend([("X", x_units, x_units, 1_050, x_close), ("Z", 1, 0, 99, 100)])
            if index == swap:
                orders.extend([("X", -x_units, -x_units, 1_000, x_close), ("Y", 2, 2, 600, y_close)])
                events.append(("X", today, "EARN", 200_000 * x_units))
            if index == last_trade:
                orders.append(("Y", -1, -1, y_close - 10, y_close))
            if index == 2:
                events.extend([("X", today, "EARN", x_units * MICRO_PER_USD),
                               ("Z", today, "NO_HOLDING_UNKNOWN_TERMS", "UNKNOWN")])
            if index == 3:
                events.append(("X", dates[2], "PAY_AFTER_TRADE", x_units * MICRO_PER_USD))
            if index == swap + 1:
                events.append(("X", dates[swap], "PAY_AFTER_TRADE", 200_000 * x_units))
            if index in {swap + 3, last_trade + 3}:
                cash += pending
                pending = 0

            price = 0
            if 2 <= index <= swap:
                old_close = 1_000 if index == 2 else 900 if index == 3 else 950
                price = x_units * (x_close - old_close) * MICRO_PER_CENT
            if index > swap:
                price = (2 if index <= last_trade else 1) * MICRO_PER_CENT
            buy, sell, fee = 0, 0, 0
            for sid, sent, fill, limit, close in orders:
                charge = abs(fill) * close * 3
                notional = abs(fill) * close * MICRO_PER_CENT
                buy += notional if fill > 0 else 0
                sell += notional if fill < 0 else 0
                fee += charge
                tables["orders"].append(dict(**marker, signal=signal, security_id=sid, order=sent, fill=fill,
                                             limit_cents=limit, close_cents=close, fee_micro=charge))
            cash -= buy + fee
            pending += sell
            earned = 0
            for sid, origin, action, amount in events:
                if action == "EARN":
                    earned += amount
                    rights += amount
                if action == "PAY_AFTER_TRADE":
                    cash += amount
                    rights -= amount
                tables["events"].append(dict(**marker, security_id=sid, origin=origin, action=action, amount_micro=amount))
            positions = []
            if 1 <= index < swap:
                positions.append(("X", x_units, x_close))
            if index >= swap:
                positions.append(("Y", 2 if index < last_trade else 1, y_close))
            equity = sum(shares * cents * MICRO_PER_CENT for _, shares, cents in positions)
            for sid, shares, cents in positions:
                tables["positions"].append(dict(**marker, security_id=sid, shares=shares, cents=cents))
            tables["daily"].append(dict(**marker, cash=cash, rights=rights, pending=pending, equity=equity,
                                       nav=cash + rights + pending + equity, price=price, earned=earned,
                                       fee=fee, buy=buy, sell=sell))
    folder.mkdir()
    for name, rows in tables.items():
        write_table(folder, name, rows)
    return schedule, tables
