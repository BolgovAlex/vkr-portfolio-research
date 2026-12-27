"""Заданные вручную проводки и оценки вымышленных книг"""

import csv
from fractions import Fraction as F
import json

from .adapter import BOOKS, DAILY_FIELDS, LOG_FIELDS, calendar, serial


START_USD = F(100_000)
PRINCIPAL = "SYN_A"
REFUSED = "SYN_REFUSED"
BASE_FEE = F(3, 10_000)


def write_rows(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def mark(index):
    return F(10) + F((index * 3) % 17 - 8, 100)


def fixture(folder, omitted=None, truncated=None):
    """Заполнить полный календарь одними и теми же заданными проводками"""
    dates, executions = calendar()
    initial, second = list(executions)[:2]
    sale_idx = dates.index(executions[second])
    folder.mkdir()
    journal = []
    for model, held0, sale_quantity in (("H", 10, 2), ("B", 20, 6), ("M", 15, 3)):
        base = folder / model
        base.mkdir()
        decisions, sent, fills, daily = [], [], [], []
        account_right = dict(security_id=PRINCIPAL, origin=dates[2], planned=dates[3], amount_micro=2_000_000)
        purchase = held0 * mark(1)
        sale = sale_quantity * mark(sale_idx)
        purchase_fee, sale_fee = purchase * BASE_FEE, sale * BASE_FEE
        for signal, execution in executions.items():
            held = 0 if signal == initial else held0 if signal == second else held0 - sale_quantity
            change = held0 if signal == initial else -sale_quantity if signal == second else 0
            orders = [(PRINCIPAL, held, change)]
            if signal == second:
                orders.append((REFUSED, 0, 1))
            for sid, held, order in orders:
                key = dict(model=model, signal=signal, security_id=sid)
                limit = 9 if sid == REFUSED or order < 0 else 11
                decisions.append(dict(**key, held_shares=held, mark_usd="10", rule="CELL", target=held + order,
                                      raw=order, sent=order, limit_usd=str(limit) if order else ""))
                if order:
                    sent.append(dict(**key, execution=execution, held_at_signal=held, signed_order=order,
                                     signal_mark_usd="10", order_limit_usd=str(limit)))
                    actual = 0 if sid == REFUSED else order
                    fill_price = mark(dates.index(execution))
                    fills.append(dict(**key, execution=execution, archived_fill=actual, fill_price_usd=str(fill_price),
                                      commission_usd=str(abs(actual) * fill_price * BASE_FEE)))
        for index, today in enumerate(dates):
            if omitted == (model, today) or (truncated is not None and model == truncated[0] and today > truncated[1]):
                continue
            quantity = 0 if index == 0 else held0 if index < sale_idx else held0 - sale_quantity
            cash = (START_USD - (purchase + purchase_fee if index else 0)
                    + (2 if index >= 3 else 0) + (sale - sale_fee if index >= sale_idx + 3 else 0))
            pending = sale - sale_fee if sale_idx <= index < sale_idx + 3 else F(0)
            rights = F(2) if index == 2 else F(0)
            equity = quantity * mark(index)
            daily.append(dict(book=model, date=today, archive_settled_usd=str(cash), archive_unsettled_usd=str(pending),
                              archive_rights_usd=str(rights), archive_equity_usd=str(equity),
                              archive_nav_usd=str(cash + pending + rights + equity)))
            if index:
                journal.append(dict(model=model, date=today, earned=[account_right] if index == 2 else [],
                                    paid=[account_right] if index == 3 else [], rights=[account_right] if index == 2 else []))
        write_rows(base / "daily.csv", DAILY_FIELDS, daily)
        for name, rows in zip(LOG_FIELDS, (decisions, sent, fills), strict=True):
            write_rows(base / f"{name}.csv", LOG_FIELDS[name], rows)
    journal.sort(key=lambda row: row["date"])
    (folder / "rights.json").write_text(json.dumps(serial(journal), ensure_ascii=False) + "\n", encoding="utf-8")
    return dates
