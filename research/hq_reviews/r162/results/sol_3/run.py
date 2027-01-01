"""Денежная сводка и проверка опоры открытых агрегатов"""

import json
from math import fsum, sqrt
from pathlib import Path
import sys

import numpy as np


SUPPORT = 5


def previous_totals(rows):
    """Сопоставимые помесячные слагаемые опубликованных агрегатов R132"""
    from r162 import feed

    columns = []
    for book in feed.BOOKS:
        states = [row["books"][book] for row in rows]
        for slip in (0, 10):
            points = [b["points"][3, slip] for b in states]
            for field in ("buys", "sells"):
                columns.append([p[field] for p in points])
            dates = tuple(range(len(rows))) if slip else ()
            columns.append(feed.logs(rows, book, 3, 10, dates))
    return columns


def public_means(series, previous=()):
    """Допуск одновременных разностей на пяти непересекающихся группах"""
    from r162.feed import EPS

    size = len(next(iter(series.values())))
    anchors = np.column_stack(previous) if previous else np.empty((size, 0))
    slices = tuple(slice(i, None, SUPPORT) for i in range(SUPPORT))
    bases = []
    for part in slices:
        block = anchors[part]
        basis, values, _ = np.linalg.svd(block, full_matrices=False)
        scale = np.finfo(float).eps * max(block.shape)
        bases.append(basis[:, values > scale * max(values, default=0.0)])

    accepted = [np.empty((len(anchors[part]), 0)) for part in slices]
    result = {}
    for key, values in series.items():
        if key[2] == "100":
            result[key] = 0.0
            continue
        vector = np.asarray(values)
        blocks = []
        for matrix, basis, part in zip(accepted, bases, slices, strict=True):
            column = vector[part]
            residual = column - basis @ (basis.T @ column)
            blocks.append(np.column_stack((matrix, residual)))
        supported = all(_supported(block, EPS) for block in blocks)
        result[key] = fsum(values) / size if supported else None
        if supported:
            accepted = blocks
    return result


def _supported(block, eps):
    n, m = block.shape
    # Нижняя граница max модуля вклада линейной разности в каждой группе
    return n >= m and np.linalg.svd(block, compute_uv=False)[-1] > 8 * sqrt(n) * eps


def for_publication(rows):
    from api import ACCESS, Stop, evaluate

    if len(rows) != 270 or sum(r["ready"] for r in rows) != 205:
        raise Stop("Не подтверждены 270 месячных переходов и 205 допусков")
    counts, gaps = evaluate(rows)
    means = public_means(gaps, previous_totals(rows))
    public_amounts, ranges = {}, {}
    for mode, books in counts.items():
        public_amounts[mode] = {}
        ranges[mode] = {}
        for book, levels in books.items():
            ranges[mode][book] = {}
            for case in ("base", "low"):
                short = [levels[str(pct)][case] for pct in ACCESS]
                ranges[mode][book][case] = [len(rows) - short[0]] + [
                    a - b for a, b in zip(short, short[1:])
                ]
            if book == "ANY":
                continue
            public_amounts[mode][book] = {
                str(pct): {case: means[mode, book, str(pct), case] for case in ("base", "low")}
                for pct in ACCESS
            }
    return {
        "result": counts,
        "required_pct_bins": ["0", "(0,25]", "(25,50]", "(50,75]", "(75,100]"],
        "required_pct_counts": ranges,
        "mean_shortfall": public_amounts,
        "mean_shortfall_status": "PARTIAL" if any(v is None for v in means.values()) else "OK",
    }


def section(summary):
    if summary.get("status") == "STOP":
        return "# Касса при дорогом исполнении\n\nSTOP - " + summary["reason"] + "\n"

    lines = [
        "# Касса при дорогом исполнении и задержке выручки",
        "",
        "На 270 месячных переходах по четырем сохраненным счетам США целевые доли "
        "заданы после затрат. При проскальзывании пересчитываются номиналы покупок "
        "и продаж при тех же целях. Если C - исходная касса, Q - оплата покупок "
        "по цене исполнения с комиссией, S - чистая выручка по продажам, "
        "нехватка возникает при Q − C − ρS > ε. Здесь ρ - доступная доля выручки, "
        "ε = 10⁻¹⁰ входящего капитала",
        "",
        "Если Q − C ≤ ε, зачета не требуется. Иначе при S > 0 минимальная доля "
        "равна (Q − C − ε)/S. Равенство допустимо. Нулевая выручка при нехватке "
        "и превышение при полном зачете останавливают расчет как нарушение баланса",
        "",
        "На общей стрессовой дате все четыре книги получают неблагоприятный сдвиг "
        "10 б.п. на сторону. Для любого счета отказ на выборе даты меняется на −1, "
        "0 или +1. Для ANY сначала берем объединение отказов четырех книг внутри "
        "месяца при одном режиме цен, затем считаем прирост индикатора. "
        "При бюджете до 27 выбираем до 27 приростов +1. Поэтому максимум равен "
        "исходному числу отказов плюс минимум из 27 и числа таких приростов. "
        "Разные столбцы максимума могут достигаться на разных общих календарях",
        "",
        "В каждой ячейке таблицы приведены исходное число отказов, число отказов "
        "на общем календаре минимума H/M и максимум при бюджете до 27 в этом порядке",
    ]
    for mode, books in summary["result"].items():
        fee = mode.split("/")[0]
        lines += [
            "",
            f"## Комиссия {fee} б.п. на сторону",
            "",
            "| Книга | 0% | 25% | 50% | 75% | 100% |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for book, levels in books.items():
            cells = [" / ".join(str(entry[key]) for key in ("base", "low", "worst"))
                     for entry in levels.values()]
            lines.append(f"| {book} | " + " | ".join(cells) + " |")
    h = summary["result"]["3/10"]["H"]["0"]
    m = summary["result"]["3/10"]["M"]["0"]
    half_h = summary["result"]["3/10"]["H"]["50"]
    half_m = summary["result"]["3/10"]["M"]["50"]
    lines += [
        "",
        f"В основном режиме без зачета выручки у H {h['base']} отказов из 270 "
        f"в исходных ценах, {h['low']} на общем календаре минимума H/M "
        f"и до {h['worst']} при свободном выборе дорогих месяцев. "
        f"Для M те же счетчики составляют {m['base']}, {m['low']} и {m['worst']}. "
        f"При половине выручки максимумы снижаются до {half_h['worst']} у H "
        f"и до {half_m['worst']} у M",
        "",
    ]
    money = summary["mean_shortfall"]["3/10"]
    selected = [money[book]["0"][case] for book in ("H", "M") for case in ("base", "low")]
    if all(value is not None for value in selected):
        hb, hl, mb, ml = (f"{100 * v:.4f}".replace(".", ",") for v in selected)
        lines += [
            f"Без выручки при той же комиссии средний дефицит H составляет "
            f"{hb}% входящего капитала в исходных ценах и {hl}% на календаре минимума H/M. "
            f"Для M соответствующие значения - {mb}% и {ml}%",
            "",
        ]
    lines += [
        "Распределение минимальной доли зачета дано в summary.json для исходных цен "
        "и общего календаря минимума H/M. Диапазон 0 означает покупку из исходной кассы. "
        "Строка ANY показывает требование, при котором проходят сразу все книги",
        "",
        "Средний дефицит считается за все 270 месяцев в долях входящей стоимости "
        "со значением ноль при достаточной кассе. Денежные оценки даны в summary.json. "
        "Проверка опоры требует вклада в каждом из пяти непересекающихся наборов месяцев "
        "и проверяет возможные разности с другими публикуемыми средними и сопоставимыми "
        "агрегатами R132. Null означает, что безопасная опора для публикации не установлена. "
        "При полном зачете средний дефицит равен нулю по проверенному балансу",
        "",
        "Кассовый отказ относится к фиксированной покупке в отдельной дате. "
        "Последующие позиции при таком отказе не пересчитывались. "
        "Расчет описывает стрессовую границу на данных разработки. "
        "Фактические сроки зачисления, отдельные выплаты и реализация последовательного "
        "счета при отказах остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(root / "research" / "hq_reviews")]
    try:
        from r162 import feed
        from api import Stop

        rows = feed.panel(data)
        try:
            summary = for_publication(rows)
        except Stop as exc:
            summary = {"result": {}, "status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"result": {}, "status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
    write(out, summary)
    return 1 if summary.get("status") == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
