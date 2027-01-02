"""Длительность отставания и возврат после арифметического снятия комиссии"""

from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r219 import feed


def _sign(left, right):
    return int(left > right) - int(left < right)


def _below_peak(series):
    peak = series[0]
    below, streak, longest = 0, 0, 0
    signs = []
    for value in series[1:]:
        sign = _sign(value, peak)
        signs.append(sign)
        below += sign < 0
        streak = streak + 1 if sign < 0 else 0
        longest = max(longest, streak)
        peak = max(peak, value)
    return {"below": below, "longest": longest, "open": int(streak > 0)}, signs


def _first_returns(series):
    """Индексы первых возвратов, включая касание исходного уровня"""
    first = [None] * len(series)
    pending = []
    for end, level in enumerate(series):
        while pending and series[pending[-1]] <= level:
            first[pending.pop()] = end
        pending.append(end)
    return first


def _horizon_counts(net, gross, horizons):
    net_returns = _first_returns(net)
    gross_returns = _first_returns(gross)
    counts = {}
    for h in horizons:
        eligible = max(0, len(net) - h)
        net_count, gross_count = 0, 0
        for start in range(eligible):
            end = start + h
            net_return, gross_return = net_returns[start], gross_returns[start]
            net_late = net_return is None or net_return > end
            gross_late = gross_return is None or gross_return > end
            net_count += net_late
            gross_count += gross_late
            if gross_late and not net_late:
                # После округления возврат net может появиться за счет равенства
                feed.require(all(net[j] <= net[start] for j in range(start + 1, end + 1)),
                             "строгий возврат net при невозврате gross")
        counts[str(h)] = {"eligible": eligible, "no_return_net": net_count, "no_return_gross": gross_count}
    return counts


def _book(net, gross, ready, horizons):
    net_stats, net_signs = _below_peak(net)
    gross_stats, gross_signs = _below_peak(gross)

    slots = list(zip(net_signs, gross_signs, strict=True))
    feed.require(all(net_sign <= 0 for net_sign, gross_sign in slots if gross_sign < 0),
                 "строгий пик net при отставании gross")
    net_only = [n < 0 <= g for n, g in slots]
    gross_only = [g < 0 <= n for n, g in slots]

    below_ready, below_cash, net_only_cash, gross_only_cash = None, None, None, None
    if ready is not None:
        below_ready = sum(n < 0 and flag == 1 for n, flag in zip(net_signs, ready, strict=True))
        below_cash = net_stats["below"] - below_ready
        net_only_cash = sum(only and flag == 0 for only, flag in zip(net_only, ready, strict=True))
        gross_only_cash = sum(only and flag == 0 for only, flag in zip(gross_only, ready, strict=True))

    return {
        "net": net_stats,
        "gross": gross_stats,
        "net_only": sum(net_only),
        "gross_only": sum(gross_only),
        "below_ready": below_ready,
        "below_cash": below_cash,
        "net_only_cash": net_only_cash,
        "gross_only_cash": gross_only_cash,
        "horizons": _horizon_counts(net, gross, horizons),
    }


def expenses(c):
    """Сводит сравнения внутри каждого ряда, затем сравнивает счетчики книг"""
    months = c.get("months")
    if c.get("id") is None or months is None:
        return {"status": "UNKNOWN", "reason": "не хватает календаря", "n": 0, "books": {}, "pairs": {}}
    feed.require(c["id"] == "STRICT" and months == feed.MONTHS, "горизонт")
    ready = c.get("ready")
    if ready is not None:
        feed.require(len(ready) == months and all(x is None or type(x) is int and x in (0, 1) for x in ready),
                     "флаги допуска")
        if None in ready:
            ready = None
        else:
            feed.require(sum(ready) == 205, "число месяцев допуска")

    net_series, gross_series = (c.get(key) or {} for key in ("net", "gross"))
    books = {}
    for name in feed.BOOKS:
        net, gross = net_series.get(name), gross_series.get(name)
        for series in (net, gross):
            if series is not None:
                feed.require(len(series) == months + 1 and all(x is None or type(x) is int for x in series),
                             "уровни")
        if any(series is None or None in series for series in (net, gross)):
            books[name] = {"status": "UNKNOWN", "reason": "не хватает уровней"}
        else:
            books[name] = _book(net, gross, ready, feed.HORIZONS)

    pairs = {}
    for pair in feed.PAIRS:
        left, right = (books[k] for k in pair.split("-"))
        if "net" in left and "net" in right:
            pairs[pair] = {
                "below_sign": _sign(left["net"]["below"], right["net"]["below"]),
                "gross_sign": _sign(left["gross"]["below"], right["gross"]["below"]),
            }
        else:
            pairs[pair] = {"status": "UNKNOWN", "reason": "не хватает уровней",
                           "below_sign": None, "gross_sign": None}

    result = {"status": "OK", "n": months, "books": books, "pairs": pairs}
    if ready is None or any("net" not in row for row in books.values()):
        result.update(status="UNKNOWN", reason="не хватает уровней или флагов допуска")
    return result


def _show(*values):
    return " / ".join("UNKNOWN" if value is None else str(value) for value in values)


def _panel(result):
    books = result["books"]
    rows = []
    for name in feed.BOOKS:
        row = books.get(name, {})
        if "net" not in row:
            rows.append([name, *["UNKNOWN"] * 5])
            continue
        net, gross = row["net"], row["gross"]
        horizon12 = row["horizons"]["12"]
        rows.append([
            name,
            _show(net["below"], gross["below"]),
            _show(row["net_only"], row["gross_only"]),
            _show(row["below_ready"], row["below_cash"]),
            _show(net["longest"], gross["longest"]),
            _show(horizon12["no_return_net"], horizon12["no_return_gross"]),
        ])

    h, m = books.get("H", {}), books.get("M", {})
    if "net" in h and "net" in m:
        answer = (f"H ниже прежнего пика {h['net']['below']} месяцев с комиссией и "
                  f"{h['gross']['below']} без нее, M - {m['net']['below']} и {m['gross']['below']} месяцев")
    else:
        answer = "UNKNOWN, не хватает уровней H или M"

    return {
        "title": "Сколько месяцев ниже прежней вершины с комиссией и без нее",
        "answer": answer,
        "columns": [
            "Счет",
            "Ниже пика net / gross, мес.",
            "Только net / только gross, мес.",
            "Ниже пика net выбор / деньги, мес.",
            "Самая длинная серия net / gross, мес.",
            "Нет возврата за 12 мес. net / gross, входов",
        ],
        "rows": rows,
        "note": ("270 закрытий, включая 205 с выбором и 65 по правилу денег. Для срока 12 месяцев 259 полных "
                 "входов. Серия ниже пика может быть незавершенной. Прежние доли и решения сохранены"),
    }


def study():
    (c,) = feed.cases()
    result = expenses(c)
    pairs = result["pairs"]
    order_changes = {
        pair: signs for pair, signs in pairs.items()
        if signs["below_sign"] is not None and signs["gross_sign"] is not None
        and signs["below_sign"] != signs["gross_sign"]
    }
    peak_counts = {name: {path: book[path]["below"] for path in ("net", "gross")}
                   for name, book in result["books"].items() if "net" in book}
    return {
        "cases": {"STRICT": result},
        "summary": {
            "status": result["status"],
            "n": result["n"],
            "below_peak_months": peak_counts,
            "H-M": pairs.get("H-M"),
            "B-M": pairs.get("B-M"),
            "order_changes": order_changes,
            "scope": "Округленные уровни на пути разработки США, снятие комиссии при прежних решениях",
        },
        "panel": _panel(result),
    }
