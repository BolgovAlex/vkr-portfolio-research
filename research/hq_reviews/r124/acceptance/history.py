"""Исторический состав, признаки и условия выбытия на дату без прогноза и сделок"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tape
from results.astra.api import ranks
from results.sol_1.api import roster
from results.sol_2.api import series, window
from results.sol_3.api import transitions
from results.sol_4.api import enrich

FIRST = "1996-12-31"
LAST = "2021-11-30"


def prefix(asof, root):
    days = [r["day"] for r in tape.read(root / "dates.csv") if r["day"] <= asof]
    if not FIRST <= asof <= LAST or not days or days[-1] != asof:
        raise ValueError("Нужна точная дата закрытия месяца с 31.12.1996 по 30.11.2021")
    if any(d[:7] != f"{1990 + i // 12:04}-{1 + i % 12:02}" for i, d in enumerate(days)):
        raise ValueError("Пропуск или повтор в календаре")
    return days


def snapshots(asof, ticker, root=tape.SHARED, *, each=False, audit=None):
    """Накапливать только уже прочитанные срезы и историю запрошенной метки"""
    days = prefix(asof, root)
    past, members, events, seen = {}, {}, [], []
    previous = None
    market = tape.months(days, root)
    stream = tape.blocks("events", days, root)
    for (day, base, extra), block in zip(market, stream, strict=True):
        current = enrich(base, extra)
        if audit is not None:
            audit(day, base, extra, current)
        seen.append(day)
        members[day] = {r["ticker"] for r in current}
        events.extend(block["rows"])
        past[day] = {r["ticker"]: r for r in current if r["ticker"] == ticker}
        if day == asof or (each and day >= FIRST):
            dates = window(seen, day)
            intervals = series(dates, {d: past[d] for d in dates}, ticker)
            for row in intervals:
                source = past[row["day"]].get(ticker)
                row["sources"] = source["sources"] if source else None
            yield {
                "day": day,
                "roster": roster(previous, current),
                "matrix": {r["ticker"]: r for r in current},
                "ranks": ranks(current),
                "history": intervals,
                "transitions": transitions(day, members, events),
            }
        previous = current


def query(asof, ticker, root=tape.SHARED, *, matrix=False):
    """Вернуть историю одной метки и по запросу все строки текущего месяца"""
    view = next(snapshots(asof, ticker, root))
    rows, scores = view.pop("matrix"), view.pop("ranks")
    view.update(
        ticker=ticker,
        current=rows.get(ticker),
        rank=scores.get(ticker),
        availability="UNKNOWN",
        trading="STOP",
    )
    if matrix:
        view.update(matrix=rows, ranks=scores)
    return view


def describe(view):
    day, ticker, r = view["day"], view["ticker"], view["roster"]
    yield f"{day}, {ticker}. В индексе {len(r['members'])}, вошли {len(r['entered'])}, вышли {len(r['exited'])}"
    row = view["current"]
    if row is not None:
        yield "Поле                           Значение      Источник     Ранг"
        for field in tape.FIELDS:
            value = row["values"][field]
            rank = view["rank"][field]
            text = "UNKNOWN" if value is None else f"{value:.9g}"
            ratio = "UNKNOWN" if rank is None else str(rank)
            yield f"{field:26} {text:>15}   {row['sources'][field]:10} {ratio}"
    else:
        yield "На эту дату точной метки нет в составе"
    h = view["history"]
    yield f"Окно {h[0]['day']} - {h[-1]['day']}, метка в составе {sum(i['state'] != 'OUTSIDE' for i in h)} из 60 месяцев"
    if ticker in view["transitions"]:
        event = view["transitions"][ticker]["event"]
        yield f"Отдельное условие на старую акцию с {event['day']} - {event['state']}"
    yield "Ретроспективный срез индекса. Доступность версии на дату UNKNOWN. Торги STOP"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day")
    parser.add_argument("ticker")
    parser.add_argument(
        "--json", action="store_true", help="Включить 60 месячных строк и очереди"
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="Весь текущий состав с полями и рангами в JSON",
    )
    args = parser.parse_args()
    try:
        view = query(args.day, args.ticker, matrix=args.matrix)
    except (ValueError, KeyError) as exc:
        parser.error(str(exc))
    if args.json or args.matrix:
        print(json.dumps(view, default=str, ensure_ascii=False, allow_nan=False))
    else:
        print(*describe(view), sep="\n")


if __name__ == "__main__":
    main()
