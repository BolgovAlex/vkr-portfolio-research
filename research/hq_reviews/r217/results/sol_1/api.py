"""Рост и оборот на одинаковых наборах непересекающихся лет"""

from collections import Counter
from math import comb
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r217 import feed


SIGNS = ("negative", "zero", "positive")

# Только опубликованные статусы лимита просадки полного пути STRICT R215
FULL_PATH_DD = {
    "B-M": "FAIL", "H-M": "PASS", "B-H": "FAIL",
    "H-E": "PASS", "B-E": "PASS", "M-E": "PASS",
}


def _one_break_selections(months, width):
    """Единственный положительный зазор до, между или после окон"""
    size, omitted = divmod(months, width)
    if not omitted:
        return set()
    return {
        tuple(i * width + (omitted if i >= gap else 0) for i in range(size))
        for gap in range(size + 1)
    }


def _series(c, windows):
    books = c.get("books") or {}
    known = {}
    for book in feed.BOOKS:
        row = books.get(book) or {}
        logs, turns = (row.get(k) for k in ("log", "turn"))
        if logs is None or turns is None:
            continue
        feed.require(len(logs) == windows and len(turns) == windows, "число окон")
        if any(v is None for v in logs) or any(v is None for v in turns):
            continue
        feed.require(all(type(v) is int for v in logs), "масштаб роста")
        feed.require(all(type(v) is int and v >= 0 for v in turns), "масштаб оборота")
        known[book] = (logs.__getitem__, turns.__getitem__)
    return known


def _counter():
    return dict(net=Counter(), cross=Counter(), exact=Counter())


def _add(row, net, growth_sign, turn_sign, growth_gap, turn_gap):
    row["net"][net] += 1
    row["cross"][growth_sign, turn_sign] += 1
    row["exact"]["growth"] += growth_gap == 0
    row["exact"]["turn"] += turn_gap == 0


def _pack(counts, n, dd_status):
    net, grid = counts["net"], counts["cross"]
    strict = grid[1, -1]
    boundary = grid[0, -1] + grid[0, 0] + grid[1, 0]
    feed.require(sum(net.values()) == n and sum(grid.values()) == n, "число сравнений")
    return dict(
        status="OK", n=n,
        net={label: net[i] for i, label in enumerate(SIGNS, -1)},
        growth={label: sum(grid[i, j] for j in (-1, 0, 1))
                for i, label in enumerate(SIGNS, -1)},
        turn={label: sum(grid[j, i] for j in (-1, 0, 1))
              for i, label in enumerate(SIGNS, -1)},
        growth_by_turn={
            label: {column: grid[i, j] for j, column in enumerate(SIGNS, -1)}
            for i, label in enumerate(SIGNS, -1)
        },
        exact_threshold=dict(growth=counts["exact"]["growth"], turn=counts["exact"]["turn"]),
        joint=dict(
            strict=strict, boundary=boundary,
            strict_with_full_path_dd=strict if dd_status == "PASS" else 0,
            boundary_with_full_path_dd=boundary if dd_status == "PASS" else 0,
        ),
    )


def _count(c, months, width):
    size, omitted = divmod(months, width)
    n = comb(size + omitted, omitted)
    one_break = _one_break_selections(months, width)
    known = _series(c, months - width + 1)
    pairs = {}
    eligible = []
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        if left in known and right in known:
            eligible.append((pair, left, right, _counter(), _counter()))

    counted = counted_breaks = 0
    for selection in feed.selections(months, width):
        counted += 1
        single = selection in one_break
        counted_breaks += single
        totals = {book: (sum(map(log, selection)), sum(map(turn, selection)))
                  for book, (log, turn) in known.items()}
        for _, left, right, all_counts, break_counts in eligible:
            left_log, left_turn = totals[left]
            right_log, right_turn = totals[right]
            net = left_log - right_log
            growth_gap = net - size * feed.DELTA
            turn_gap = left_turn - right_turn - size * feed.LIMIT
            signs = (feed.sign(net, size), feed.sign(growth_gap, size), feed.sign(turn_gap, size))
            _add(all_counts, *signs, growth_gap, turn_gap)
            if single:
                _add(break_counts, *signs, growth_gap, turn_gap)

    feed.require(counted == n and counted_breaks == len(one_break), "число календарей")
    counts_by_pair = {pair: (all_counts, breaks) for pair, _, _, all_counts, breaks in eligible}
    for pair in feed.PAIRS:
        dd_status = FULL_PATH_DD[pair]
        if pair not in counts_by_pair:
            pairs[pair] = dict(status="UNKNOWN", reason="MISSING_ANNUAL_SERIES", full_path_dd=dd_status)
            continue
        all_counts, breaks = counts_by_pair[pair]
        pairs[pair] = dict(
            _pack(all_counts, n, dd_status), full_path_dd=dd_status,
            one_break=_pack(breaks, len(one_break), dd_status),
        )
    all_known = len(eligible) == len(feed.PAIRS)
    result = dict(status="OK" if all_known else "UNKNOWN", n=n, one_break_n=len(one_break), pairs=pairs)
    if not all_known:
        result["reason"] = "MISSING_ANNUAL_SERIES"
    return result


def growth(c):
    """Сводные счетчики для всех 22-летних наборов и одного разрыва"""
    return _count(c, feed.MONTHS, feed.WIDTH)


def _summary(result):
    main = {}
    for pair in ("B-M", "H-M"):
        row = result["pairs"][pair]
        if row["status"] != "OK":
            main[pair] = dict(status="UNKNOWN", reason=row["reason"])
            continue
        single = row["one_break"]
        added_signs = {
            k: [label for label in SIGNS if row[k][label] and not single[k][label]]
            for k in ("net", "growth", "turn")
        }
        main[pair] = dict(
            status="OK", net=row["net"], net_one_break=single["net"],
            joint=row["joint"], joint_one_break=single["joint"],
            signs_seen_only_in_full_family=added_signs, full_path_dd=row["full_path_dd"],
        )
    return dict(n=result["n"], one_break_n=result["one_break_n"], primary=main)


def _panel(result):
    rows = []
    for pair, row in result["pairs"].items():
        if row["status"] != "OK":
            rows.append([pair, "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN"])
        else:
            rows.append([
                pair, str(row["growth"]["positive"]), str(row["turn"]["negative"]),
                str(row["joint"]["strict"]), str(row["one_break"]["joint"]["strict"]),
                str(row["joint"]["strict_with_full_path_dd"]),
            ])
    hm = result["pairs"]["H-M"]
    bm = result["pairs"]["B-M"]
    sentences = []
    if hm["status"] == "OK":
        count = hm["net"]["negative"]
        single = hm["one_break"]["net"]["negative"]
        sentences.append(
            f'H уступает M по росту в {count} из {result["n"]} наборов '
            f'и в {single} из {result["one_break_n"]} наборов с одним разрывом'
        )
    if bm["status"] == "OK" and bm["net"]["negative"] == result["n"]:
        sentences.append("B уступает M по росту во всех наборах")
    return dict(
        title="Рост и оборот на наборах непересекающихся лет",
        answer=". ".join(sentences) or "Совместный результат UNKNOWN",
        columns=[
            "Пара", "Рост выше порога, все", "Оборот ниже лимита, все",
            "Рост и оборот, все", "Рост и оборот, один разрыв", "С исходной просадкой, все",
        ],
        rows=rows,
        note=(
            f'Все числа обозначают наборы. Всего {result["n"]}, с одним разрывом {result["one_break_n"]}. '
            "В каждом наборе 22 года. Сочетания строгие по росту и обороту. Последний столбец "
            "добавляет опубликованный лимит просадки за полный путь STRICT. Наборы перекрываются"
        ),
    )


def study():
    (c,) = feed.cases()
    result = growth(c)
    return dict(cases={"STRICT": result}, summary=_summary(result), panel=_panel(result))
