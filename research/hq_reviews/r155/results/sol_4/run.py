"""Публичные счетчики проверки связи полугодий R155"""

import csv
import json
from pathlib import Path
import sys


COUNTS = (
    "windows", "independent_pass", "ordered_pass", "disjoint_all_pass",
    "disjoint_dependent", "disjoint_all_fail", "independent_pass_not_guaranteed",
    "independent_pass_all_fail", "independent_fail_all_pass",
    "ordered_pass_not_guaranteed", "ordered_fail_some_pass", "ordered_agrees_adjacent",
)


def _stopped(book, reason):
    return dict(book=book, status="STOP", reason=reason, **dict.fromkeys(COUNTS))


def _book(book, rows, feed, api):
    if (
        tuple(row["t"] for row in rows) != tuple(range(feed.HISTORY, feed.LAST + 1))
        or any(len(row["x"]) != feed.PAIRS or len(row["y"]) != feed.PAIRS for row in rows)
    ):
        raise ValueError("Календарь или размер окна")
    results = api.disjoint(rows)
    counters = dict.fromkeys(COUNTS, 0)
    counters["windows"] = len(rows)
    n = feed.PAIRS
    for row, lo, hi, ordered in zip(
        rows, results["low"], results["high"], results["ordered"], strict=True
    ):
        independent = 20 * row["bad_ind"] <= n**2
        chronological = 20 * ordered <= n
        guaranteed, impossible = 20 * hi <= n, 20 * lo > n
        counters["independent_pass"] += independent
        counters["ordered_pass"] += chronological
        counters["disjoint_all_pass"] += guaranteed
        counters["disjoint_dependent"] += not guaranteed and not impossible
        counters["disjoint_all_fail"] += impossible
        counters["independent_pass_not_guaranteed"] += independent and not guaranteed
        counters["independent_pass_all_fail"] += independent and impossible
        counters["independent_fail_all_pass"] += not independent and guaranteed
        counters["ordered_pass_not_guaranteed"] += chronological and not guaranteed
        counters["ordered_fail_some_pass"] += not chronological and not impossible
        counters["ordered_agrees_adjacent"] += ordered == row["bad_adj"]
    if (
        sum(counters[name] for name in ("disjoint_all_pass", "disjoint_dependent", "disjoint_all_fail"))
        != len(rows)
        or counters["ordered_agrees_adjacent"] != len(rows)
        or counters["independent_pass_all_fail"] > counters["independent_pass_not_guaranteed"]
        or not counters["disjoint_all_pass"] <= counters["ordered_pass"]
        <= len(rows) - counters["disjoint_all_fail"]
    ):
        raise ValueError("Противоречие итогов")
    return dict(book=book, status="OK", reason="", **counters)


def analyze(panel, feed, api):
    if feed.HALF != api.HALF:
        raise ValueError("Длина блока")
    n = feed.PAIRS
    repeated = sum(n - d for d in range(1, min(n, 2 * feed.HALF)))
    if int(api._allowed(n).sum()) != n**2 - repeated:
        raise ValueError("Маска и счетчик повторов")
    books = {}
    for book in feed.BOOKS:
        try:
            books[book] = _book(book, panel[book], feed, api)
        except (ValueError, KeyError):
            books[book] = _stopped(book, "INPUT_CONTRACT")
    return dict(
        status="OK" if all(r["status"] == "OK" for r in books.values()) else "STOP",
        windows_per_book=feed.ORIGINS,
        lookback_months=feed.HISTORY,
        half_year_months=feed.HALF,
        marginal_size=n,
        independent_pairs=n**2,
        overlap_pairs=repeated,
        allowed_pairs=n**2 - repeated,
        permutation_limit=n // 20,
        independence_limit=n**2 // 20,
        future_outcome="UNKNOWN",
        state_compatibility="UNKNOWN",
        books=books,
    )


def _table_row(result, columns):
    return " | ".join(
        "STOP" if result[key] is None else str(result[key]) for key in columns
    )


def section(summary):
    h = summary["books"]["H"]
    if h["status"] == "OK":
        headline = (
            f"У исторического Келли H лимит годовой потери выполнен при всех "
            f"соединениях без общих месяцев в {h['disjoint_all_pass']} из "
            f"{h['windows']} окон. Независимость на полном наборе дает допуск "
            f"в {h['independent_pass']} окнах. В {h['independent_pass_not_guaranteed']} "
            "из этих окон есть разрешенная связь, нарушающая лимит"
        )
    else:
        headline = "Расчет по историческому Келли имеет статус STOP"

    overlap_pct = f"{100 * summary['overlap_pairs'] / summary['independent_pairs']:.2f}".replace(".", ",")
    lines = [
        "# Годовой лимит при непересекающихся полугодиях",
        "",
        headline,
        "",
        f"В каждом окне из {summary['lookback_months']} прошлых месяцев "
        f"использованы две маргинальные выборки по {summary['marginal_size']} "
        f"полугодий. При независимости все {summary['independent_pairs']} "
        f"условных пар равновероятны. Из них {summary['overlap_pairs']} "
        f"({overlap_pct}%) используют хотя бы один месяц дважды. После запрета остаются "
        f"{summary['allowed_pairs']} допустимых ячеек для сопоставления",
        "",
        "| Счет | Окон | Независимость проходит | Без общих месяцев, все проходят | "
        "Допуск зависит от связи | Ни один не проходит | Хронология проходит |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    first = (
        "windows", "independent_pass", "disjoint_all_pass", "disjoint_dependent",
        "disjoint_all_fail", "ordered_pass",
    )
    for result in summary["books"].values():
        lines.append(f"| {result['book']} | {_table_row(result, first)} |")

    lines += [
        "",
        "| Счет | Независимость проходит, гарантии нет | Из них ни одна связь не проходит | "
        "Независимость нарушает, все связи проходят | Хронология проходит, гарантии нет |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    second = (
        "independent_pass_not_guaranteed", "independent_pass_all_fail",
        "independent_fail_all_pass", "ordered_pass_not_guaranteed",
    )
    for result in summary["books"].values():
        lines.append(f"| {result['book']} | {_table_row(result, second)} |")

    lines += [
        "",
        "Первый блок i покрывает месяцы от i до i+5, второй блок j от j+6 до j+11. "
        "Пересечение возникает точно при 1 ≤ i − j ≤ 11. Для каждого такого "
        "смещения k исключается 49 − k пар. Простое равное взвешивание "
        "оставшихся ячеек изменило бы обе маргинали. Например, у первой строки "
        "49 разрешенных партнеров, а у строки с индексом 11 их 38",
        "",
        "После умножения масс на 49 допустимая матрица имеет единичные суммы "
        "строк и столбцов. В графе ее положительных ячеек любая группа строк "
        "имеет не меньше столбцов-соседей, поскольку каждый столбец принимает "
        "не более единицы массы. По теореме Холла существует совершенное "
        "сопоставление. Из матрицы можно вычесть наименьшую массу по его "
        "ребрам и повторить с оставшимися одинаковыми суммами строк и столбцов. "
        "На каждом шаге исчезает хотя бы одно ребро. Так получаем выпуклую "
        "смесь разрешенных перестановок, поэтому крайние вероятности "
        "строгого превышения достигаются на перестановках",
        "",
        "В перестановке допустимо до двух произведений строго ниже 0,75 "
        "из 49, при полной независимости до 120 из 2401. Равенство 0,75 "
        "проходит порог. Все сравнения выполнены над целыми числителями "
        "с общей шкалой двух маргиналей",
        "",
        "При хронологии второй блок начинается после конца первого, то есть j ≥ i. "
        "Средние индексы в двух равномерных "
        "маргиналях совпадают, поэтому среднее j − i равно нулю. При "
        "неотрицательных разностях вся масса лежит на j = i. Это восстанавливает "
        "исходные смежные годовые окна на каждом счете, включая дробные связи. "
        "Допуск диагонали дает пример проходящей связи, а гарантию определяет "
        "максимум по всему разрешенному набору",
        "",
        "Вымышленный пример. У X множители 0,5 и 1, у Y множители 1,5 и 1 "
        "в указанном порядке. Исходное смежное соединение дает 0,75 и 1, "
        "оба проходят лимит. При обмене "
        "партнерами произведения 0,5 и 1,5 дают одно строгое превышение. "
        "Обмен требует пересечения хотя бы в одной паре. Запрет повторного "
        "месяца сужает число нарушений с диапазона от нуля до одного до нуля",
        "",
        "Счетчики относятся к 199 перекрывающимся окнам на прежних счетах "
        "США при 3 б.п. на сторону. Даже непересекающиеся полугодия могут "
        "иметь несовместимые остатки, деньги и информацию на стыке. "
        "Совместимость состояний и последующий исход имеют статус UNKNOWN. "
        "Оценка относится к сценарным связям, проверка S08 на собственной "
        "траектории требуется отдельно",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with (out / "disjoint.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=("book", "status", "reason", *COUNTS), lineterminator="\n")
        writer.writeheader()
        writer.writerows(summary["books"].values())
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r155 import feed
    from r155.results.sol_4 import api

    try:
        panel = feed.panel(data)
    except (ValueError, OSError):
        panel = {}
    write(out, analyze(panel, feed, api))


if __name__ == "__main__":
    main(sys.argv[1:])
