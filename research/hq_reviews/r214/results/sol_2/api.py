"""Точные границы тройных совпадений по опубликованным попарным счетчикам."""

import sys
from decimal import Decimal, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r214 import feed


LABELS = feed.LABELS
RANKS = (*LABELS, "UNKNOWN")
B, H = (LABELS.index(model) for model in ("B", "H"))
OBJECTIVES = ("B", "H", "total", "opposite")
PERIOD_PARTS = ("STRICT", "LATE")


def _matrix(table):
    if table is None:
        raise KeyError("попарная таблица")
    feed.require(isinstance(table, dict), "формат попарной таблицы")
    result = []
    for label in LABELS:
        row = table[label]
        feed.require(isinstance(row, dict), "формат строки попарной таблицы")
        values = tuple(row[column] for column in LABELS)
        if any(value in (None, "UNKNOWN") for value in values):
            raise KeyError("счетчик")
        feed.require(row.keys() == set(LABELS), "категории попарной таблицы")
        feed.require(all(type(value) is int and value >= 0 for value in values), "недопустимый счетчик")
        result.append(values)
    feed.require(table.keys() == set(LABELS), "категории попарной таблицы")
    return tuple(result)


def _columns(matrix):
    return tuple(map(sum, zip(*matrix)))


def _marginals(c):
    active, unknown = c["active"], c["rank_unknown"]
    if unknown is None or unknown == "UNKNOWN":
        raise KeyError("нет числа неизвестных рангов")
    feed.require(
        type(active) is int and type(unknown) is int and 0 <= unknown <= active,
        "число активных месяцев или неизвестных рангов",
    )
    tables = c["counts"]
    loss_rank = _matrix(tables["LOSS_RANK"])
    loss_growth = _matrix(tables["LOSS_GROWTH"])
    rank_growth = _matrix(tables["RANK_GROWTH"])
    feed.require(_columns(loss_rank) == tuple(map(sum, rank_growth)), "несогласованные суммы рангов")
    feed.require(sum(map(sum, loss_growth)) == active, "сумма месяцев по потере и росту")

    unknown_loss = tuple(sum(full) - sum(known) for full, known in zip(loss_growth, loss_rank))
    unknown_growth = tuple(full - known for full, known in zip(_columns(loss_growth), _columns(rank_growth)))
    feed.require(
        min(unknown_loss + unknown_growth) >= 0 and sum(unknown_loss) == sum(unknown_growth) == unknown,
        "несогласованные суммы при неизвестном ранге",
    )
    loss_rank = tuple(row + (missing,) for row, missing in zip(loss_rank, unknown_loss))
    rank_growth = rank_growth + (unknown_growth,)
    return loss_rank, loss_growth, rank_growth


def _row_options(total, caps):
    if not caps:
        if total == 0:
            yield ()
        return
    low = max(0, total - sum(caps[1:]))
    high = min(total, caps[0])
    for first in range(low, high + 1):
        for rest in _row_options(total - first, caps[1:]):
            yield (first, *rest)


def _rank_slices(rows, columns, caps):
    """Таблицы потери и роста одного ранга с заданными суммами и пределами."""
    def place(index, owed, prefix):
        capacity = caps[index]
        if index == len(rows) - 1:
            if sum(owed) == rows[index] and all(value <= cap for value, cap in zip(owed, capacity)):
                yield (*prefix, owed)
            return
        limits = tuple(min(value, cap) for value, cap in zip(owed, capacity))
        for row in _row_options(rows[index], limits):
            rest = tuple(value - used for value, used in zip(owed, row))
            yield from place(index + 1, rest, (*prefix, row))

    yield from place(0, columns, ())


def _joint_tables(loss_rank, loss_growth, rank_growth):
    """Целочисленные таблицы, которые одновременно дают три заданных проекции."""
    order = sorted(range(len(RANKS)), key=lambda index: sum(rank_growth[index]))

    def place(position, remaining, prefix):
        rank = order[position]
        rows = tuple(row[rank] for row in loss_rank)
        columns = rank_growth[rank]
        if position == len(order) - 1:
            if tuple(map(sum, remaining)) == rows and _columns(remaining) == columns:
                yield dict((*prefix, (RANKS[rank], remaining)))
            return
        for layer in _rank_slices(rows, columns, remaining):
            residual = tuple(tuple(left - used for left, used in zip(a, b)) for a, b in zip(remaining, layer))
            yield from place(position + 1, residual, (*prefix, (RANKS[rank], layer)))

    yield from place(0, loss_growth, ())


def _witness(table):
    rows = []
    for i, loss in enumerate(LABELS):
        for rank in RANKS:
            for j, growth in enumerate(LABELS):
                count = table[rank][i][j]
                if count:
                    rows.append([loss, rank, growth, count])
    return rows


def _bounds(marginals, period):
    minimum, maximum = {}, {}
    for table in _joint_tables(*marginals):
        both_b, both_h = table["B"][B][B], table["H"][H][H]
        opposite = table["B"][B][H] + table["H"][H][B]
        for name, count in zip(OBJECTIVES, (both_b, both_h, both_b + both_h, opposite)):
            if name not in minimum or count < minimum[name][0]:
                minimum[name] = count, table
            if name not in maximum or count > maximum[name][0]:
                maximum[name] = count, table
    feed.require(bool(minimum), "пустое множество совместных таблиц")
    return {
        name: {
            "low": minimum[name][0],
            "high": maximum[name][0],
            "witnesses": {
                "low": {period: _witness(minimum[name][1])},
                "high": {period: _witness(maximum[name][1])},
            },
        }
        for name in OBJECTIVES
    }


def _share(table):
    numerator = table[B][B] + table[H][H]
    denominator = sum(table[i][j] for i in (B, H) for j in (B, H))
    result = {"numerator": numerator, "denominator": denominator}
    if not denominator:
        return dict(result, status="UNKNOWN", reason="нет месяцев с двумя строгими победителями", share=None)
    with localcontext() as ctx:
        ctx.prec = 55
        return dict(result, status="OK", share=format(Decimal(numerator) / denominator, "f"))


def _with_periods(c, marginals):
    parts = c["parts"]
    feed.require(
        isinstance(parts, dict) and parts.keys() == set(PERIOD_PARTS),
        "состав объединенного окна",
    )
    for period, part in parts.items():
        feed.require(part["period"] == period and part["weight"] == c["weight"], "окно или вес части")
    windows = {period: _marginals(parts[period]) for period in PERIOD_PARTS}
    strict, late = (windows[period] for period in PERIOD_PARTS)
    for pooled, first, second in zip(marginals, strict, late):
        added = tuple(tuple(a + b for a, b in zip(row_first, row_second))
                      for row_first, row_second in zip(first, second))
        feed.require(pooled == added, "попарные счетчики ALL не равны сумме окон")

    strict_bounds, late_bounds = (_bounds(windows[period], period) for period in PERIOD_PARTS)
    return {
        name: {
            "low": strict_bounds[name]["low"] + late_bounds[name]["low"],
            "high": strict_bounds[name]["high"] + late_bounds[name]["high"],
            "witnesses": {
                edge: strict_bounds[name]["witnesses"][edge] | late_bounds[name]["witnesses"][edge]
                for edge in ("low", "high")
            },
        }
        for name in OBJECTIVES
    }


def _unavailable(status, reason):
    return {"status": status, "reason": reason, "feasible": False if status == "STOP" else None, "bounds": {}}


def concordance(c):
    """Границы по одному окну. Для ALL поле parts задает входы STRICT и LATE."""
    result = {}
    try:
        period = c["period"]
        feed.require(period in feed.PERIODS and c["weight"] in feed.WEIGHTS, "окно или схема весов")
        marginals = _marginals(c)
        loss_rank, loss_growth, rank_growth = marginals
        result = {
            "status": "OK",
            "active": c["active"],
            "feasible": True,
            "rank_unknown": c["rank_unknown"],
            "unknown_marginals": {
                "loss": dict(zip(LABELS, (row[-1] for row in loss_rank))),
                "growth": dict(zip(LABELS, rank_growth[-1])),
            },
            "shares": {"LOSS_GROWTH": _share(loss_growth), "RANK_GROWTH": _share(rank_growth)},
            "bounds": _bounds(marginals, period),
        }
        if period == "ALL":
            pooled = result.pop("bounds")
            result["pooled_bounds"] = pooled
            if c.get("parts") is None:
                return result | _unavailable("UNKNOWN", "нет раздельных счетчиков STRICT и LATE")
            split = _with_periods(c, marginals)
            result["bounds"] = split
            result["pooling_gap"] = {
                name: {
                    "low_drop": split[name]["low"] - pooled[name]["low"],
                    "high_raise": pooled[name]["high"] - split[name]["high"],
                }
                for name in OBJECTIVES
            }
    except KeyError:
        return result | _unavailable("UNKNOWN", "нет части попарных счетчиков")
    except ValueError as exc:
        return result | _unavailable("STOP", str(exc).removeprefix("STOP "))
    return result


def _display(bounds):
    low, high = bounds["low"], bounds["high"]
    return str(low) if low == high else f"от {low} до {high}"


def _panel(cases):
    primary = cases["STRICT/EQUAL"]
    if primary["status"] == "OK":
        bounds = primary["bounds"]
        answer = (
            f'Тройные победы в STRICT при равных весах - {_display(bounds["total"])} '
            f'из {primary["active"]} активных месяцев. Победы B - {_display(bounds["B"])}'
        )
    else:
        answer = f'Тройные победы B при равных весах в STRICT - {primary["status"]}'
    rows = []
    for period in feed.PERIODS:
        for weight in feed.WEIGHTS:
            case = cases[f"{period}/{weight}"]
            cells = [
                _display(case["bounds"][name]) if case["status"] == "OK" else case["status"]
                for name in OBJECTIVES
            ]
            active = feed.PERIODS[period][1]
            rows.append([f"{period}, {active} мес., {weight}", *cells])
    return {
        "title": "Совпадение побед по потере, рангу и росту",
        "answer": answer,
        "columns": [
            "Окно и веса", "Тройные победы B, мес.", "Тройные победы H, мес.",
            "Все тройные победы, мес.", "Противоположный рост, мес.",
        ],
        "rows": rows,
        "note": (
            "Числа относятся к активным месяцам. Противоположный рост считается при одном строгом "
            "победителе по потере и рангу. Для ALL границы складываются по STRICT и LATE"
        ),
    }


def _summary(cases):
    strict = {}
    for weight in feed.WEIGHTS:
        case = cases[f"STRICT/{weight}"]
        strict[weight] = {
            "status": case["status"],
            "bounds": {
                name: {"low": bound["low"], "high": bound["high"]}
                for name, bound in case["bounds"].items()
            },
        }
    return {
        "strict": strict,
        "late": {
            "rank_unknown": cases["LATE/EQUAL"].get("rank_unknown"),
            "comment": "Месяцы без ранга сохраняются в сравнении потери с ростом",
        },
        "all": {
            "pooling_gap": {weight: cases[f"ALL/{weight}"].get("pooling_gap") for weight in feed.WEIGHTS},
            "comment": "Раздельные ограничения по двум окнам сужают или сохраняют границы общей таблицы",
        },
    }


def study():
    inputs = feed.cases()
    by_id = {c["id"]: c for c in inputs}
    feed.require(
        len(by_id) == len(inputs)
        and by_id.keys() == {f"{period}/{weight}" for period in feed.PERIODS for weight in feed.WEIGHTS},
        "неполная сетка окон и весов",
    )
    cases = {}
    for key, c in by_id.items():
        period, weight = c["period"], c["weight"]
        feed.require(
            feed.PERIODS.get(period) == (c["months"], c["active"], c["end"]) and key == f"{period}/{weight}",
            "несогласованный календарь",
        )
        if period == "ALL":
            c = dict(c, parts={p: by_id[f"{p}/{weight}"] for p in PERIOD_PARTS})
        cases[key] = concordance(c)
    return {"cases": cases, "summary": _summary(cases), "panel": _panel(cases)}
