"""Локальная команда истории сохраненных решений R133"""

import argparse
import json
import sys
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r133 import feed
from r133.results.sol_2.api import history, walk
from r133.results.sol_2.replay import WalkStop


def date(root, day, *, after=False, private=False):
    """Показать сигнал отдельной даты, раскрывая детали по явной опции"""
    last = None
    try:
        for row in walk(root, day, after):
            last = row
    except WalkStop as error:
        return {"public": error.public(), "private": None}
    if last is None:
        raise ValueError("Нет записи по запрошенной дате")
    job, orders, _, before, closed = last
    books = {}
    local = {}
    for book in feed.BOOKS:
        order, state = orders[book], before[book]
        end = closed[book] if closed is not None else None
        books[book] = dict(prior=state["prior"], positive=sum(x > 0 for x in order["x"]),
                           positions=sum(x > 0 for x in state["positions"].values()),
                           status=end["status"] if end is not None else "OUTCOME_UNOPENED",
                           substitution=end["missing_weight"] > 0 if end is not None else None)
        if private:
            local[book] = {
                "before": state, "targets": dict(zip(job["keys"], order["x"], strict=True)),
                "turnover": order["turnover"], "exit": order["exit"], "fee": order["fee"], "closed": end,
            }
    return {
        "public": dict(day=day, end=job["end"], ready=job["ready"], eligible=len(job["keys"]),
                       books=books, scope="AFTER" if after else "SIGNAL", status="OK_CONDITIONAL"),
        "private": local if private else None,
    }


def _number(value):
    return "UNKNOWN" if value is None else f"{value:,.2f}".replace(",", " ").replace(".", ",")


def headline(summary):
    ledger = summary["audit"]
    lines = [f'R133  {summary["status"]}  {ledger["reproduced_signals"]}/{ledger["calendar_signals"]} сигналов',
             "Горизонт     Закрытие    Книга  NAV USD         CAGR       Просадка"]
    for phase in ("strict", "flat"):
        for book in feed.BOOKS:
            row = summary[phase]["books"][book]
            cagr = _number(None if row["cagr"] is None else 100 * row["cagr"])
            drawdown = _number(None if row["max_drawdown"] is None else 100 * row["max_drawdown"])
            lines.append(f'{phase.upper():<12} {(row["end"] or "UNKNOWN"):<11} {book:<6} '
                         f'{_number(row["nav_usd"]):>13}  {cagr:>8} %  {drawdown:>8} %')
    lines.append("Сводка по годам доступна через --json")
    if summary["stop"]:
        fault = summary["stop"]
        lines.append(f'STOP  {fault["day"]}  {fault["stage"]}  {fault["reason"]}')
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--date", metavar="YYYY-MM-DD", help="Отдельный сигнал")
    parser.add_argument("--after", action="store_true", help="Открыть закрытие выбранного месяца")
    parser.add_argument("--private", action="store_true", help="Открыть локальные позиции выбранной даты")
    parser.add_argument("--json", action="store_true", help="Выдать открытую сводку по годам в JSON")
    args = parser.parse_args()
    if args.date is None and (args.after or args.private):
        parser.error("--after и --private требуют --date")
    try:
        if args.date is not None:
            result = date(args.data, args.date, after=args.after, private=args.private)
        else:
            result = history(args.data)
    except (ValueError, OSError):
        raise SystemExit("STOP - недоступен запрошенный сигнал") from None
    if args.date is not None or args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(headline(result))


if __name__ == "__main__":
    main()
