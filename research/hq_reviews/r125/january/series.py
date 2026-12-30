"""Изменения за фактический месяц в двух отдельных дневных архивах США"""

import argparse
import csv
import hashlib
import json
import math
import sys
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path

import exchange_calendars as xcals

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parents[1]))
from r125.acceptance import outcomes

pairs = outcomes.pairs
tape = pairs.tape
NAMES = ("yahoo_long", "fnspid")
PERIOD = ("1991-11-29", "1995-01-31")


def inputs():
    files = {}
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        digest, name = line.split()
        path = REPO / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Изменен вход {path.name}")
        if path.name != "calendar.csv":
            source, ticker = path.stem.rsplit("_", 1)
            if source not in NAMES or (source, ticker) in files:
                raise ValueError("Неверная опись дневных рядов")
            files[source, ticker] = path
    if len(files) != 9:
        raise ValueError("Неполная опись дневных рядов")
    return files


def sessions():
    if version("exchange_calendars") != "4.13.3":
        raise ValueError("Нужен exchange_calendars 4.13.3")
    cal = xcals.get_calendar("XNYS", start="1991-11-01", end="1995-02-28")
    dates = cal.sessions.strftime("%Y-%m-%d").tolist()
    periods = tape.read(HERE.parent / "calendar.csv")[:38]
    out = {}
    for r in periods:
        s, e = r["start"], r["end"]
        window = dates[dates.index(s) : dates.index(e) + 1]
        if len(window) != int(r["sessions"]) + 1 or window[1:] != [
            d for d in dates if d[:7] == e[:7]
        ]:
            raise ValueError(f"Расхождение календаря {s}")
        out[s, e] = window
    days = [d for d in tape.dates(PERIOD[1]) if PERIOD[0] <= d]
    if list(pairwise(days)) != list(out) or len(out) != 38:
        raise ValueError("Границы R124 и R125 не совпали")
    return out


def read_prices(stream, wanted, source):
    lines = iter(stream)
    header = next(csv.reader([next(lines)], strict=True))
    adj = "adjclose" if source == "yahoo_long" else "adj close"
    raw_col, adj_col = header.index("close"), header.index(adj)
    if header[0] != "date" or len(set(header)) != len(header):
        raise ValueError("Неверная схема")
    values = {}
    # В этих файлах дата без кавычек, одна сессия на физическую строку
    for line in lines:
        day = line[:10]
        if day not in wanted or line[10:11] != ",":
            continue
        if day in values:
            values[day] = "DUPLICATE"
            continue
        try:
            row = next(csv.reader([line], strict=True))
            raw, corrected = float(row[raw_col]), float(row[adj_col])
            if len(row) != len(header) or not all(
                math.isfinite(x) and x > 0 for x in (raw, corrected)
            ):
                raise ValueError
            values[day] = (raw, corrected)
        except (ValueError, IndexError, csv.Error):
            values[day] = "INVALID"
    return values


def missing(reason):
    return {"value": None, "reason": reason}


def estimate(days, prices, eligibility):
    if eligibility not in ("OK", "NOT_21_SESSIONS", "NO_ENDPOINT"):
        return missing(eligibility)
    if prices is None:
        return missing("NO_FILE")
    for day in days:
        value = prices.get(day, "MISSING")
        if isinstance(value, str):
            return missing(value + "_" + day)
    change = prices[days[-1]][1] / prices[days[0]][1] - 1
    if not math.isfinite(change) or change <= -1:
        return missing("INVALID_RATIO")
    return {"value": change, "reason": "OK"}


def compare(row, daily, ticker, start, end):
    a, b = [row[name]["value"] for name in NAMES]
    if a is None or b is None:
        return {"sign": "UNKNOWN" if a is None and b is None else "ONE_SOURCE"}
    raw = [
        daily[name, ticker][end][0] / daily[name, ticker][start][0] - 1
        for name in NAMES
    ]
    if not all(math.isfinite(x) and x > -1 for x in raw):
        raise ValueError("Некорректное отношение close")
    return {
        "sign": "CONFLICT"
        if min(a, b) < 0 < max(a, b)
        else "ONE_ZERO"
        if (a == 0) != (b == 0)
        else "SAME",
        "abs_adj_bps": abs(a - b) * 10000,
        "abs_close_bps": abs(raw[0] - raw[1]) * 10000,
    }


def monthly(selected):
    """Только пары из выбранного окна, без обращения к следующему месяцу"""
    if not selected:
        return
    wanted = {d for days in selected.values() for d in days}
    daily = {}
    for key, path in inputs().items():
        with path.open(encoding="utf-8", newline="") as stream:
            daily[key] = read_prices(stream, wanted, key[0])
    days = sorted({d for edges in selected for d in edges})
    base = {}
    for day, rows, _ in tape.months(days):
        base[day] = {r["ticker"]: r for r in rows}
        if len(base[day]) != len(rows):
            raise ValueError("Повтор в составе")
    for (s, e), dates in selected.items():
        events = {r["ticker"] for r in tape.event_rows([s, e]) if s <= r["day"] <= e}
        values = {}
        for t, first in base[s].items():
            end = base[e].get(t)
            old = outcomes.exact(
                {
                    "ticker": t,
                    "start": s,
                    "end": e,
                    "sessions": len(dates) - 1,
                    "start_seen": first["observed"],
                    "crossing": t in events,
                    "end_status": "OUTSIDE"
                    if not end
                    else "SEEN"
                    if end["observed"]
                    else "NO_CLOSE",
                    "endpoint": end["values"]["momentum_21"] if end else None,
                }
            )
            values[t] = {
                "s03": old,
                **{
                    name: estimate(dates, daily.get((name, t)), old["reason"])
                    for name in NAMES
                },
            }
            values[t]["daily_comparison"] = compare(values[t], daily, t, s, e)
        yield s, e, values


def query(asof, ticker, local=None):
    starts = set(pairs.span(asof)[-60:])
    periods = {k: v for k, v in sessions().items() if k[0] in starts and k[1] < asof}
    data = {(s, e): values.get(ticker) for s, e, values in monthly(periods)}
    if local is None:
        result = {
            "asof": asof,
            "ticker": ticker,
            "observability": "UNKNOWN",
            "trading": "STOP",
            "history": [
                {"start": s, "end": e, "sessions": len(periods[s, e]) - 1}
                for s, e in data
            ],
        }
    else:
        result = outcomes.query(asof, ticker, local)
    for line in result["history"]:
        key = line["start"], line["end"]
        entry = data.get(key)
        if key in data and local is not None:
            if (entry is None) != (line["status"] == outcomes.OUTSIDE) or line[
                "snapshot"
            ]["value"] is not None:
                raise ValueError("Расхождение с составом или снимком R125")
            if entry and (
                entry["s03"] != line["s03"] or line["sessions"] != len(periods[key]) - 1
            ):
                raise ValueError("Расхождение S03 и дневной проверки")
        for name in NAMES:
            line[name] = (
                entry[name]
                if entry
                else missing("OUTSIDE" if key in data else "OUT_OF_SCOPE")
            )
        line["daily_comparison"] = (
            entry["daily_comparison"] if entry else {"sign": "UNKNOWN"}
        )
    return result


def at_end(result, end):
    """Короткий ответ за один месяц, цены и денежный счет не выводим"""
    row = next((x for x in result["history"] if x["end"] == end), None)
    if row is None:
        raise ValueError("Конец месяца вне запрошенного окна")
    text = [
        f"{result['ticker']} | {row['start']} - {end} | на {result['asof']}",
        "Изменение скорректированной цены, ретроспективно",
    ]
    for k in ("snapshot", "s03", *NAMES):
        if k in row:
            value = row[k]["value"]
            answer = (
                f"{value:+.4%}" if value is not None else "UNKNOWN, " + row[k]["reason"]
            )
            text.append(f"{k}  {answer}")
    if row["daily_comparison"]["sign"] in ("CONFLICT", "ONE_ZERO"):
        text.append("Знаки дневных источников расходятся, выбор не сделан")
    return "\n".join(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asof")
    parser.add_argument("ticker")
    parser.add_argument("--local", type=Path)
    parser.add_argument("--end", help="Показать одно закрытие месяца вместо JSON")
    args = parser.parse_args()
    try:
        result = query(args.asof, args.ticker, args.local)
        print(
            at_end(result, args.end)
            if args.end
            else json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        )
    except ValueError as exc:
        parser.error(str(exc))
