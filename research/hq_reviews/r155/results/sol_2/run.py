"""Описательная проверка годовых прогнозов без публикации отдельных окон"""

import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import _cases, _metrics, feed
from disclosure import MIN_WINDOWS, publishable


BOOKS = ("H", "B", "M", "E")
METRICS = ("score_adj", "score_ind", "delta")


def _iid_minimum():
    """Минимум для верхней 95% границы 5% при нуле превышений"""
    alpha = Fraction(1, 20)
    no_exceedance = 1 - Fraction(1, 20)
    chance = Fraction(1)
    n = 0
    while chance > alpha:
        chance *= no_exceedance
        n += 1
    return n


def _phases(calendar, cases):
    totals = [Fraction()] * feed.YEAR
    for t, case in zip(calendar, cases, strict=True):
        totals[t % feed.YEAR] += case.ind - case.adj
    return dict(negative=sum(x < 0 for x in totals), positive=sum(x > 0 for x in totals),
                zero=sum(x == 0 for x in totals))


def _fixed(value, places):
    scale = 10 ** places
    ticks = round(value * scale)
    whole, remainder = divmod(abs(ticks), scale)
    return f"{'-' if ticks < 0 else ''}{whole}.{remainder:0{places}d}"


def summarize(panel, outcomes):
    calendar = tuple(range(feed.HISTORY, feed.LAST + 1))
    if set(panel) != set(BOOKS) or set(outcomes) != set(BOOKS):
        raise ValueError("Состав книг")
    cases = {}
    bases = {}
    for book in BOOKS:
        rows, actual = panel[book], outcomes[book]
        if tuple(row["t"] for row in rows) != calendar or len(actual) != feed.ORIGINS:
            raise ValueError("Календарь прогноза и оценки")
        scores = _cases(rows, actual)
        cases[book] = scores
        bases[book] = (tuple(case.adj for case in scores), tuple(case.ind for case in scores))

    release = publishable(bases)
    estimates = {}
    for book, items in cases.items():
        stats = _metrics(items)
        n = len(items)
        passes = {
            "pass_adj": sum(row.pass_adj for row in items),
            "pass_ind": sum(row.pass_ind for row in items),
            "pass_miss_adj": sum(row.pass_adj and row.over_limit for row in items),
            "pass_miss_ind": sum(row.pass_ind and row.over_limit for row in items),
        }
        over = {key: stats[key] for key in ("over_adj", "over_ind", "over_limit")}
        direction = "UNKNOWN"
        if book in release:
            delta = stats["delta"]
            direction = "INDEPENDENT_LOWER" if delta < 0 else "HISTORICAL_LOWER" if delta > 0 else "EQUAL"
        estimates[book] = dict(
            n=n, **passes, **over,
            **{f"{key}_pct": _fixed(Fraction(100 * value, n), 4) for key, value in over.items()},
            **{f"{key}_bp": _fixed(stats[key] * 10_000, 6) if book in release else None for key in METRICS},
            score_status="OK" if book in release else "UNKNOWN", direction=direction,
            phases=_phases(calendar, items),
        )
    return dict(
        status="OK", origin_count=feed.ORIGINS, horizon_months=feed.YEAR,
        history_months=feed.HISTORY, phase_count=feed.YEAR,
        longest_phase=max(sum(t % feed.YEAR == phase for t in calendar) for phase in range(feed.YEAR)),
        iid_zero_exceed_min=_iid_minimum(), books=estimates, guarantee="UNKNOWN",
    )


def _fmt(value, places=3, signed=False):
    if value is None:
        return "UNKNOWN"
    spec = f"+.{places}f" if signed else f".{places}f"
    return format(Decimal(value), spec).replace(".", ",")


def section(result):
    title = "# Проверка VaR95 на следующих 12 месяцах"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    lines = [
        title,
        "",
        "На каждой дате H, B, M и E использованы последние 60 уже закрытых месяцев прежнего счета "
        "США при комиссии 3 б.п. на сторону. Историческая связь дает 49 смежных годовых пар "
        "полугодий. Независимость соединяет те же выборки во всех 2401 комбинациях равной массы. "
        "Прогноз фиксируется до открытия результата следующих 12 месяцев. "
        "Отдельная единица проверки - один последующий год. По каждому счету 199 таких дат",
        "",
        "Для прогноза q и последующей потери l квантильный штраф равен "
        "(0,95 − 1{l < q})(l − q). Недооценка потери штрафуется с весом 0,95, "
        "переоценка - с весом 0,05. Чем меньше средний штраф, тем точнее прогноз по этому правилу. "
        "Положительная разность означает больший штраф при независимости",
        "",
        "| Счет | Штраф при исторической связи, б.п. | Штраф при независимости, б.п. | Независимость минус история, б.п. |",
        "| --- | ---: | ---: | ---: |",
    ]
    for book, row in result["books"].items():
        lines.append(f"| {book} | {_fmt(row['score_adj_bp'])} | {_fmt(row['score_ind_bp'])} | {_fmt(row['delta_bp'], signed=True)} |")
    lines.extend([
        "",
        "| Счет | Выше исторического VaR | Выше VaR при независимости | Выше 25% | Сбой при допуске по истории | Сбой при допуске по независимости |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for book, row in result["books"].items():
        rates = " | ".join(f"{row[key]} ({_fmt(row[f'{key}_pct'], 2)}%)" for key in ("over_adj", "over_ind", "over_limit"))
        lines.append(f"| {book} | {rates} | {row['pass_miss_adj']} из {row['pass_adj']} | "
                     f"{row['pass_miss_ind']} из {row['pass_ind']} |")
    lines.extend([
        "",
        "Доли строгих превышений рассчитаны от 199 исходов по счету. Сбой при допуске - последующая "
        "потеря строго выше 25% при прогнозе не выше 25%. Равенство прогнозу или лимиту "
        "в счет превышений не входит",
        "",
        "| Счет | Фаз с меньшим штрафом при независимости | С большим | С равным |",
        "| --- | ---: | ---: | ---: |",
    ])
    for book, row in result["books"].items():
        phase = row["phases"]
        lines.append(f"| {book} | {phase['negative']} | {phase['positive']} | {phase['zero']} |")
    lines.extend([
        "",
        "Фаза - остаток номера даты прогноза при делении на 12. Внутри фазы годовые исходы "
        "не пересекаются по месяцам. Для каждой фазы определен знак среднего парного "
        "контраста. По счету приведены только числа направлений",
        "",
    ])
    lines.extend(_interpretation(result))
    lines.extend([
        "",
        "Даже в искусственной модели независимых одинаковых испытаний при нуле превышений "
        "односторонняя верхняя 95% граница равна 1 − 0,05^(1/n). Чтобы она была не выше 5%, "
        f"нужно 0,95^n ≤ 0,05, то есть как минимум {result['iid_zero_exceed_min']} испытаний. "
        f"В самой длинной фазе имеется {result['longest_phase']} годовых исходов. "
        "Эта граница не применяется как оценка к перекрывающимся исходам",
        "",
        "Квантильный штраф проверяет качество двух готовых прогнозов на последующих месяцах. "
        "Гарантия лимита требует проверки всех допустимых связей полугодий. "
        "Оценка описывает прежние счета на данных разработки и не заменяет S08 "
        "с повторным принятием решений. UNKNOWN в таблице штрафов означает, "
        f"что выпуск требует опоры не менее {MIN_WINDOWS} непересекающихся годовых исходов",
    ])
    return "\n".join(lines) + "\n"


def _interpretation(result):
    row = result["books"]["H"]
    verdict = {
        "INDEPENDENT_LOWER": "Для основного счета H средний штраф ниже при независимости",
        "HISTORICAL_LOWER": "Для основного счета H средний штраф ниже при исторической связи",
        "EQUAL": "Для основного счета H средние штрафы совпали",
        "UNKNOWN": "Численная разность штрафов для основного счета H остается UNKNOWN",
    }[row["direction"]]
    lines = [verdict]
    if row["direction"] == "INDEPENDENT_LOWER" and row["phases"]["negative"] == result["phase_count"]:
        lines[0] += " на всем срезе и в каждой календарной фазе"
    if 20 * row["over_ind"] > row["n"]:
        lines.extend([
            "",
            f"У H последующая потеря превысила VaR при независимости в {row['over_ind']} из {row['n']} "
            "случаев. Наблюдаемая доля выше номинальных 5%. Это описательное сравнение "
            "по перекрывающимся исходам",
        ])
    equal = result["books"]["E"]
    if (equal["direction"] == "INDEPENDENT_LOWER" and equal["phases"]["negative"] > 0
            and equal["phases"]["positive"] > 0):
        lines.extend(["", "У E меньший средний штраф при независимости сочетается с разными "
                      "знаками на календарных фазах. Среднее учитывает размер выигрышей и проигрышей"])
    return lines


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    figures = [
        dict(book=book, **{k: v for k, v in row.items() if k != "phases"},
             **{f"phase_{k}": value for k, value in row["phases"].items()})
        for book, row in result["books"].items()
    ]
    with (out / "evaluation.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(figures[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in row.items()} for row in figures)


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        panel, outcomes = feed.panel(data, evaluate=True)
        result = summarize(panel, outcomes)
    except FileNotFoundError:
        result = dict(status="UNKNOWN", reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", reason="Нарушена структура, оценка позиции или календарь")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
