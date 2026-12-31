"""Парные сводки R149 с общей календарной опорой"""

from copy import deepcopy
import csv
import json
from math import fsum
from pathlib import Path
import sys

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import EPS, ZERO, _factor, _factors, _log_gap, _plans
from bootstrap import BLOCKS, DRAWS, SEED, block_indices, bounds
from release import Release


BOOKS = ("H", "B", "M")
PAIRS = {"J-K": ("J", "K"), "K-W": ("K", "W"), "J-W": ("J", "W")}
METRICS = ("log_bp", "downside_bp")
MONTHS = 270
ACTIVE = 205


def _loss(factor):
    return max(ZERO, 1 - factor)


def _pair(left, right):
    return dict(log_bp=_log_gap(left, right), downside_bp=_loss(left) - _loss(right))


def _prior(row, plans):
    # Арифметические опоры ранее раскрытых сводок и номинала Sol 1
    extra = plans["J"]["stock"] - plans["K"]["stock"]
    known = dict(
        extra=extra, extra_ready=extra if row["ready"] else ZERO,
        former_extra=plans["J"]["stock"] - plans["W"]["stock"],
    )
    half = row["plans"][50]
    if half is not None:
        known.update({f"r148_half_{key}": value for key, value in _pair(
            _factor(half["best"], row["r"]), _factor(half[half["winner"]], row["r"])
        ).items()})
    if row["clip"] is not None and row["ray"] is not None:
        known.update({f"r147_full_{key}": value for key, value in _pair(
            _factor(row["clip"], row["r"]), _factor(row["ray"], row["r"])
        ).items()})
    return known


def measure(row, growth):
    record = dict(day=row["day"], end=row["end"], ready=row["ready"], pairs=None, signs=None,
                  same_jk=False, prior={})
    plans = _plans(row)
    if plans is None:
        return record
    factors = _factors(plans, row)
    for name, value in factors.items():
        if abs(float(value) - growth(plans[name], row)) > float(EPS):
            raise ValueError("Сверка с общим закрытием")
    values = {label: _pair(factors[left], factors[right]) for label, (left, right) in PAIRS.items()}
    for key in METRICS:
        if abs(fsum(values[label][key] for label in PAIRS if label != "J-W") - values["J-W"][key]) > float(EPS):
            raise ValueError("Тождество разностей")
    record.update(
        pairs=values, prior=_prior(row, plans),
        signs={label: (factors[left] > factors[right]) - (factors[left] < factors[right])
               for label, (left, right) in PAIRS.items()},
        same_jk=(plans["J"]["q"], plans["J"]["cost"]) == (plans["K"]["q"], plans["K"]["cost"]),
    )
    return record


def _vectors(books):
    return {
        (book, pair, metric): np.asarray(
            [row["pairs"][pair][metric] if row["pairs"] is not None else ZERO for row in rows], dtype=float
        )
        for book, rows in books.items() for pair in PAIRS for metric in METRICS
    }


def _reserved(books):
    for rows in books.values():
        for key in ("extra", "extra_ready", "former_extra", "r148_half_log_bp", "r148_half_downside_bp",
                    "r147_full_log_bp", "r147_full_downside_bp"):
            yield [row["prior"].get(key, ZERO) for row in rows]


def _points(books, vectors, release):
    results = {}
    for book, rows in books.items():
        valid = [row for row in rows if row["pairs"] is not None]
        n = len(valid)
        complete = n == len(rows)
        output = dict(months=len(rows), paired=n, stop=len(rows) - n,
                      identical_jk_plans=sum(row["same_jk"] for row in valid),
                      identity="OK" if n else "UNKNOWN", pairs={})
        for pair in PAIRS:
            signs = [row["signs"][pair] for row in valid]
            output["pairs"][pair] = dict(wins=signs.count(1), losses=signs.count(-1), ties=signs.count(0),
                                         means=dict.fromkeys(METRICS))
        if complete:
            for field in METRICS:
                series = {pair: vectors[book, pair, field] for pair in PAIRS}
                if abs(fsum(series["J-K"]) + fsum(series["K-W"]) - fsum(series["J-W"])) > float(EPS):
                    raise ValueError("Сверка разложения средних")
                output["pairs"]["J-W"]["means"][field] = release.mean(series["J-W"], n)
                trial = deepcopy(release)
                residual = {pair: trial.mean(series[pair], n) for pair in ("J-K", "K-W")}
                if all(value is not None for value in residual.values()):
                    for pair, value in residual.items():
                        output["pairs"][pair]["means"][field] = value
                    release = trial
        results[book] = output
    return results, release


def _intervals(vectors, points, release, shared):
    intervals = {str(block): {book: dict.fromkeys(METRICS) for book in BOOKS} for block in BLOCKS}
    if shared != MONTHS:
        return intervals
    for block in BLOCKS:
        indices = block_indices(shared, block)
        draw = {key: values[indices].mean(axis=1) for key, values in vectors.items()}
        for book in BOOKS:
            for metric in METRICS:
                a, b, whole = (draw[book, pair, metric] for pair in PAIRS)
                if np.max(np.abs(a + b - whole)) > float(EPS):
                    raise ValueError("Разложение бутстрепной выборки")
                key = (book, "J-K", metric)
                values = vectors[key]
                limits, evidence = bounds(draw[key], indices, values)
                if points[book]["pairs"]["J-K"]["means"][metric] is None:
                    continue
                trial = deepcopy(release)
                if all(trial.allow(vector, origin=values) for vector in evidence):
                    intervals[str(block)][book][metric] = [round(10_000 * limit, 6) for limit in limits]
                    release = trial
    return intervals


def summarize(rows, scope, growth):
    books = {book: [] for book in BOOKS}
    for row in rows:
        books[row["book"]].append(measure(row, growth))
    calendar = [(row["day"], row["end"], row["ready"]) for row in books["H"]]
    for book, data in books.items():
        if [(row["day"], row["end"], row["ready"]) for row in data] != calendar:
            raise ValueError("Несопоставимые календари")
        if sum(row["pairs"] is not None for row in data) != scope[book]["0"]:
            raise ValueError("Счетчики допуска")
    if len(calendar) != MONTHS or len({day for day, _, _ in calendar}) != MONTHS or sum(
        ready for _, _, ready in calendar
    ) != ACTIVE:
        raise ValueError("Границы строгой выборки")

    series = _vectors(books)
    active = [i for i, (_, _, ready) in enumerate(calendar) if ready]
    known = [series[book, "J-W", key] for book in BOOKS if scope[book]["0"] == MONTHS for key in METRICS]
    release = Release(MONTHS, _reserved(books), known, active)
    points, release = _points(books, series, release)
    shared = sum(all(books[book][i]["pairs"] is not None for book in BOOKS) for i in range(MONTHS))
    intervals = _intervals(series, points, release, shared)
    return dict(
        status="OK", annual_var="UNKNOWN", scope=scope, books=points,
        bootstrap=dict(pair="J-K", calendar_months=MONTHS, common_months=shared, draws=DRAWS,
                       seed=SEED, block_lengths=list(BLOCKS), intervals=intervals),
    )


def number(value, signed=True):
    if value is None:
        return "UNKNOWN"
    value = round(value, 3) or 0
    return (f"{value:+.3f}" if signed else f"{value:.3f}").replace(".", ",")


def bracket(interval):
    if interval is None:
        return "UNKNOWN"
    return f"[{number(interval[0])}, {number(interval[1])}]"


def section(result):
    if result["status"] != "OK":
        return f"# Совместное решение сверх сокращения покупок\n\n**{result['status']}** - {result['reason']}\n"

    text = [
        "# Совместное решение сверх сокращения покупок",
        "",
        "На 270 месячных переходах по каждой из книг США H, B и M с конца декабря 1996 года "
        "до июня 2019 года сравниваются три готовых пакета до поступления выручки. "
        "J - совместный выбор номиналов и денег, K - сокращение покупок при сохранении "
        "продаж полного пакета, W - лучший по номиналу из двух прежних планов после "
        "ограничения кассой. В каждом среднем учтены 65 денежных месяцев",
        "",
        "| Книга | Пара | Пар | STOP | Рост выше | Рост ниже | Равенство | Изменение лог-роста, б.п. | Изменение потери, б.п. |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, summary in result["books"].items():
        for label, item in summary["pairs"].items():
            text.append(f"| {book} | {label} | {summary['paired']} | {summary['stop']} | "
                        f"{item['wins']} | {item['losses']} | {item['ties']} | "
                        f"{number(item['means']['log_bp'])} | {number(item['means']['downside_bp'])} |")
    residuals = [result["books"][book]["pairs"]["J-K"]["means"] for book in BOOKS]
    if all(item[metric] is not None for item in residuals for metric in METRICS):
        gains = ", ".join(number(item["log_bp"]) for item in residuals)
        loss = ", ".join(number(item["downside_bp"]) for item in residuals)
        text.extend([
            "",
            f"Относительно K средний лог-рост J изменился у H, B и M на {gains} "
            f"логарифмического б.п. в месяц соответственно. Изменение средней потери в том "
            f"же порядке составило {loss} простого б.п.",
        ])
        text[-1] = text[-1].removesuffix(".")
    first = [result["books"][book]["pairs"]["K-W"]["means"]["log_bp"] for book in BOOKS]
    if all(value is not None for value in first) and all(
        item["log_bp"] is not None and value > abs(item["log_bp"]) for value, item in zip(first, residuals, strict=True)
    ):
        values = ", ".join(number(value) for value in first)
        text.extend([
            "",
            f"Основная часть среднего лог-прироста относительно W получена уже при переходе к K. "
            f"Этот шаг дает у H, B и M {values} логарифмического б.п. соответственно",
        ])
    text.extend([
        "",
        "Разности берутся в направлении первого плана минус второй. Потеря равна "
        "max(1 − G, 0), где G - месячный множитель после расходов. Положительная "
        "разность потерь означает больший средний спад капитала в первом плане. "
        "Знаки считаются до округления. Для роста и потери проверено тождество "
        "J−W = (J−K) + (K−W) на общих закрытиях",
        "",
        "| Книга | Блок, месяцев | Интервал лог-разрыва J−K, б.п. | Интервал разности потерь J−K, б.п. |",
        "| --- | ---: | ---: | ---: |",
    ])
    for block, books in result["bootstrap"]["intervals"].items():
        for book, metrics in books.items():
            text.append(f"| {book} | {block} | {bracket(metrics['log_bp'])} | {bracket(metrics['downside_bp'])} |")
    text.extend([
        "",
        "Для каждого размера блока выполнены 10 000 круговых выборок. Одни и те же "
        "блоки применяются ко всем книгам и парам. Основной размер блока 6 месяцев, "
        "проверки чувствительности используют 3 и 12. Пределы - линейные процентили "
        "2,5% и 97,5%. Это оценка изменчивости на данных разработки",
    ])
    levels = result["bootstrap"]["intervals"]
    main = levels["6"]
    if all(main[book][metric] is not None and main[book][metric][0] > 0
           for book in BOOKS for metric in METRICS):
        text.extend([
            "",
            "При основном блоке все нижние границы выше нуля и для лог-разрыва, "
            "и для разности потерь. Остаточный прирост на данных разработки "
            "сопровождается увеличением средней потери во всех трех книгах",
        ])
        if all(levels[block][book][metric] is not None and levels[block][book][metric][0] > 0
               for block in ("3", "12") for book in BOOKS for metric in METRICS):
            text[-1] += ". Тот же знак сохраняется при блоках 3 и 12 месяцев"
    text.extend([
        "",
        "UNKNOWN отмечает недостаточную опору для публикации или неполный календарь. "
        "Каждое сравнение относится к одному закрытию на сохраненном исходном счете. "
        "Годовой VaR и независимый результат остаются UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def _csv(path, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in record.items()} for record in records)


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    comparisons = []
    for book, summary in result["books"].items():
        for pair, item in summary["pairs"].items():
            comparisons.append(dict(book=book, pair=pair, paired=summary["paired"], stop=summary["stop"],
                                    wins=item["wins"], losses=item["losses"], ties=item["ties"], **item["means"]))
    _csv(out / "comparison.csv", comparisons)
    intervals = []
    for block, books in result["bootstrap"]["intervals"].items():
        for book, metrics in books.items():
            limits = {f"{metric}_{key}": bounds[i] if bounds is not None else None
                      for metric, bounds in metrics.items() for i, key in enumerate(("low", "high"))}
            intervals.append(dict(block=block, book=book, pair="J-K", **limits))
    _csv(out / "intervals.csv", intervals)


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    scope = {book: dict.fromkeys(("0", "50", "100")) for book in BOOKS}
    try:
        from r149 import feed

        rows = tuple(feed.walk(data, outcomes=True))
        scope = feed.scope(rows)
        result = summarize(rows, scope, feed.growth)
    except FileNotFoundError:
        result = dict(status="UNKNOWN", scope=scope, reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", scope=scope, reason="Нарушена структура, оценка закрытия или допустимость плана")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
