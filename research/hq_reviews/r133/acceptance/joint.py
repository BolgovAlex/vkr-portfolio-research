"""Воспроизвести функции выпуска и сохранить только открытые счетчики и сводки"""

import csv
import json
from itertools import product
from math import isclose
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r133 import feed, portfolio as app
from r133.results.sol_2.api import walk
from r133.results.sol_2.analytics import collect

BASE = HERE.parents[1] / "r131/acceptance/output"
PRACTICAL = feed.DAYS[feed.DAYS.index(feed.LATE) :]


def require(ok, *reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def table(role, filename):
    return rows(app.ROLES / role / "output" / (filename + ".csv"))


def unique(data, *fields):
    result = {tuple(r[k] for k in fields): r for r in data}
    require(len(data) == len(result), "Дубликат", fields)
    return result


def same(x, y):
    require(isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-8), x, y)


def validate_history(result):
    require(
        result["status"] == "OK_CONDITIONAL" and result["stop"] is None, "Остановка"
    )
    require(
        result["audit"]["year_handoffs"] == 24
        and result["audit"]["book_year_handoffs"] == 96,
        "Смена года",
    )
    baseline = app.load(BASE / "summary.json")
    sol2 = app.load(app.ROLES / "sol_2/output/summary.json")
    sol1 = unique(table("sol_1", "horizons"), "horizon", "book")
    for label, n in (("strict", 270), ("flat", 300)):
        require(
            result[label] == sol2[label] and result[label]["months"] == n,
            "Горизонт",
            label,
        )
        for k, r in result[label]["books"].items():
            ref = baseline[label]["books"][k]
            t = sol1[label, k]
            require(
                t["status"] == "OK"
                and int(t["plans"]) == n
                and r["cash_rule_months"] == 65,
                "Пропуск",
                k,
            )
            for x, y in (
                ("nav", "nav_usd"),
                ("cagr", "cagr"),
                ("drawdown", "max_drawdown"),
                ("fees", "fees_usd"),
                ("turnover", "turnover"),
                ("substitutions", "substitutions"),
            ):
                same(ref[x], r[y])
            for x, y in (
                ("nav", "nav_usd"),
                ("buy_usd", "buy_usd"),
                ("sell_usd", "sell_usd"),
                ("turnover", "turnover"),
                ("fee_usd", "fees_usd"),
            ):
                same(t[x], r[y])
            same(
                float(t["composition_exit_usd"]) + float(t["cash_exit_usd"]),
                r["exit_usd"],
            )
            same(int(t["composition_exits"]) + int(t["cash_exits"]), r["exits"])
            require(result["first_missing"][k]["end"] == "2019-07-31", "Первый пропуск")
    years = unique(table("astra", "years"), "year")
    require(len(years) == 25 and len(result["years"]) == 100, "Годы")
    for row, (yr, k) in zip(
        result["years"], product(range(1997, 2022), feed.BOOKS), strict=True
    ):
        year = years[str(yr),]
        require(
            int(row["year"]) == yr
            and row["book"] == k
            and row["months"] == 12
            and row["ready_months"] == int(year["ready"])
            and row["cash_rule_months"] == int(year["cash"]),
            "Год",
            yr,
            k,
        )
    require(result["years"] == sol2["years"], "Изменились годовые результаты")


def nominal(cases):
    s = table("sol_3", "positions")
    require(s == table("sol_4", "positions") and len(s) == 548, "Срезы")
    calendar = unique(table("sol_3", "calendar"), "day", "book")
    prices = unique(table("sol_4", "dates"), "day", "book")
    original = unique(rows(BASE / "positions.csv"), "day", "book")
    require(len(prices) == len(calendar) == len(original) == 548, "Размер срезов")
    totals = dict(
        slices=0,
        priced=0,
        all_whole=0,
        transferable=0,
        pending=0,
        unknown=0,
        complete_prices_unknown_calendar=0,
    )
    for (day, k), r in zip(product(PRACTICAL, feed.BOOKS), s, strict=True):
        require((day, k) == (r["day"], r["book"]), "Порядок срезов")
        t, u = calendar[day, k], prices[day, k]
        raw = cases[day, k]
        entry = raw["independent_entry"]
        require(
            t["end"] == u["end"] == raw["end"]
            and t["entry_session"] == u["entry_session"] == entry["entry_session"],
            "Даты",
        )
        require(
            t["control"] == "MATCH"
            and t["status"] == "OK"
            and (entry["common_session"] or "UNKNOWN") == t["shared_session"]
            and (entry["common_session"] or "") == u["common_session"],
            "Общая граница",
        )
        for field in ("positive", "missing"):
            require(t[field] == u[field] == r[field], "Счетчик", field)
        for field in (
            "targets",
            "positive",
            "missing",
            "zero",
            "transferred",
            "censored",
            "transfer_unknown",
        ):
            require(
                str(entry[field]) == u[field] == original[day, k][field],
                "Целые",
                day,
                k,
                field,
            )
        for field, v in entry["claims"].items():
            require(
                ("UNKNOWN" if v is None else str(v))
                == t[field]
                == original[day, k][field],
                "Права",
                day,
                k,
                field,
            )
        require(
            (entry["claims"]["shared"] is None)
            == (entry["common_session"] is None)
            == (day == feed.LAST),
            "Правый край",
        )
        require(
            entry["positive"] + entry["missing"] + entry["zero"] == entry["targets"]
            and entry["positive"]
            == entry["transferred"] + entry["censored"] + entry["transfer_unknown"],
            "Разложение",
        )
        priced = entry["missing"] == 0 and entry["targets"] > 0
        whole = priced and entry["zero"] == 0
        full = whole and entry["transferred"] == entry["positive"]
        require(str(full) == u["all_three"], "Перенос")
        totals["slices"] += 1
        totals["priced"] += priced
        totals["all_whole"] += whole
        totals["transferable"] += full
        totals["pending"] += entry["claims"]["pending"]
        totals["unknown"] += entry["claims"]["unknown"]
        totals["complete_prices_unknown_calendar"] += int(
            t["price_complete_uncertain_calendar"]
        )
    return totals


def encode_line(record):
    return (
        json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n"
    )


def run(root, output):
    app.example()
    signals = table("astra", "signals")
    require(
        signals == table("sol_1", "signals") == table("sol_2", "signals")
        and len(signals) == 1200,
        "Календарь",
    )
    control = unique(rows(BASE / "calendar.csv"), "day", "book")
    states = {}
    closes = {}
    cuts = iter(feed.cuts(root))

    def stream():
        for record, expected in zip(
            walk(root, feed.LAST, True), feed.DAYS, strict=True
        ):
            job = record[0]
            day = job["day"]
            require(day == expected, "Сигнал")
            cut = None if day < feed.LATE else next(cuts)
            for k in feed.BOOKS:
                row = app.signal(record, k, False)
                t = row["trades_in_weights"]
                require(
                    t["status"] == "OK" and 0 <= t["exits"] <= t["sells"],
                    "Инструкции",
                    day,
                    k,
                )
                states[day, k] = row
                later = app.after_month(record, k, cut, False)
                ref = control[day, k]
                require(
                    row["prior"] == ref["prior"]
                    and later["end"] == ref["end"]
                    and later["phase"] == ref["status"]
                    and later["substitution"] == bool(int(ref["missing"])),
                    "Статус",
                    day,
                    k,
                )
                closes[day, k] = later
            yield record
        require(next(cuts, None) is None, "Лишний кадр")

    result, from_account, _ = collect(stream())
    validate_history(result)
    for expected, actual, row in zip(
        signals, from_account, states.values(), strict=True
    ):
        require({k: str(v) for k, v in actual.items()} == expected, "Входы")
        d = row["decision"]
        require(
            int(expected["positive"]) == d["positive"]
            and int(expected["eligible"]) == d["eligible"]
            and int(expected["ready"]) == int(d["ready"]),
            "Допуск",
        )
    metrics = nominal(closes)
    output.mkdir()
    (output / "history.json").write_text(app.encode(result) + "\n", encoding="utf-8")
    (output / "signals.jsonl").write_text(
        "".join(map(encode_line, states.values())), encoding="utf-8"
    )
    (output / "after.jsonl").write_text(
        "".join(
            encode_line(dict(day=d, book=k, after=v)) for (d, k), v in closes.items()
        ),
        encoding="utf-8",
    )
    (output / "coverage.json").write_text(app.encode(metrics) + "\n", encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
