"""Счетчики и разложение прогнозного выигрыша R161 Sol 1"""

import argparse
from itertools import product
import json
from math import fsum
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import STATUS, curvature, feed, own_status, same
from r152.feed import loss


MIN_SUPPORT = 5


def terms(row, model, name):
    """Первый порядок и неположительная поправка относительно U"""
    if not row["ready"]:
        return 0.0, 0.0
    paths = row["paths"][model]
    base = row["A"] + paths @ np.asarray(row["x"]["U"])
    step = np.asarray(row["p"][name]) - np.asarray(row["p"]["U"])
    feed.require(base.size > 0 and np.isfinite(base).all() and base.min() > 0, "Капитал сценария")
    change = (paths @ step) / base
    first = fsum(change) / len(change)
    correction = -fsum(loss(v) for v in change) / len(change)
    direct = row["f"][model][name] - row["f"][model]["U"]
    feed.require(abs(fsum((first, correction, -direct))) <= feed.EPS, "Разложение прогноза")
    return first, correction


def _safe(new, known):
    """Проверить суммы и разности компонент, в том числе с опубликованными итогами R154"""
    size = len(new)
    # Достаточно одного знака каждой пары противоположных контрастов
    contrasts = [
        c for c in product((-1, 0, 1), repeat=size + len(known))
        if next((v for v in c[:size] if v), 0) > 0
    ]
    values = np.asarray(contrasts) @ np.asarray((*new, *known))
    support = np.count_nonzero(np.abs(values) > feed.EPS, axis=1)
    nonzero = np.any(values != 0, axis=1)
    return not np.any(nonzero & (support < MIN_SUPPORT))


def public_decomposition(rows):
    series = {m: [] for m in feed.LAWS}
    for row in rows:
        for m in feed.LAWS:
            old_first, old_curve = terms(row, m, m)
            new_first, new_curve = terms(row, m, "X" + m)
            feed.require(new_first <= old_first + feed.EPS, "Линейный максимум")
            series[m].append((new_first, new_curve, old_first, old_curve))
    if not rows:
        return dict.fromkeys(feed.LAWS)

    columns = {m: tuple(zip(*values, strict=True)) for m, values in series.items()}
    known = tuple(v for m in feed.LAWS for v in columns[m][2:])
    allowed = {m: _safe(columns[m][:2], known) for m in feed.LAWS}
    if all(allowed.values()):
        new = tuple(v for m in feed.LAWS for v in columns[m][:2])
        if not _safe(new, known):
            allowed = dict.fromkeys(feed.LAWS, False)

    result = {}
    for m, values in series.items():
        if not allowed[m]:
            result[m] = None
            continue
        n = len(values)
        result[m] = {
            "first_order": fsum(a for a, _, _, _ in values) / n,
            "curvature": fsum(b for _, b, _, _ in values) / n,
            "gain": fsum(fsum((a, b)) for a, b, _, _ in values) / n,
            "refinement": fsum(fsum((a, b, -c, -d)) for a, b, c, d in values) / n,
            "linear_change": fsum(a - c for a, _, c, _ in values) / n,
            "curvature_change": fsum(b - d for _, b, _, d in values) / n,
        }
    return result


def either(statuses):
    if "YES" in statuses:
        return "YES"
    return "UNKNOWN" if "UNKNOWN" in statuses else "NO"


def additional(rows):
    result = {
        "choice": 0,
        "own_unknown": dict.fromkeys(feed.LAWS, 0),
        "optima_status": {key: dict.fromkeys(STATUS, 0) for key in ("same", "different")},
        "either": {key: dict.fromkeys(STATUS, 0) for key in ("linear", "exact")},
    }
    for row in rows:
        if not row["choice"]:
            continue
        result["choice"] += 1
        for m in feed.LAWS:
            result["own_unknown"][m] += own_status(row, m) == "UNKNOWN"
        kind = "same" if same(row["p"]["XH"], row["p"]["XB"]) else "different"
        result["optima_status"][kind][feed.classify(row["bound"])] += 1
        for kind, names in (("linear", ("H", "B")), ("exact", ("XH", "XB"))):
            flags = [feed.classify(row["regrets"][name]) for name in names]
            result["either"][kind][either(flags)] += 1
    return result


def bp(number):
    return f"{number * 10_000:+.5f}".replace(".", ",")


def triple(counts):
    return " / ".join(str(counts[key]) for key in STATUS)


def section(summary):
    counts, extra, effects = (summary[k] for k in ("result", "diagnostics", "decomposition"))
    choice = extra["choice"]
    status = extra["optima_status"]
    either_candidate = extra["either"]
    table = [
        "| Прогноз | Покупки изменились | Своя потеря > δ | Своя потеря UNKNOWN | Линейный пакет | Пакет X |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    split = [
        "| Прогноз | Первый порядок X | Кривизна X | X − U | X − линейный | Первый порядок X − линейный | Кривизна X − линейный |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for m in feed.LAWS:
        c = counts[m]
        table.append(
            f"| {m} | {c['changed']} | {c['own_fail']} | {extra['own_unknown'][m]} | "
            f"{triple(c['linear_status'])} | {triple(c['exact_status'])} |"
        )
        if effects[m] is None:
            split.append(f"| {m} | UNKNOWN | | | | | |")
        else:
            split.append("| " + m + " | " + " | ".join(bp(v) for v in effects[m].values()) + " |")
    table = "\n".join(table)
    split = "\n".join(split)
    different = sum(status["different"].values())
    own_yes = {m: choice - counts[m]["own_fail"] - extra["own_unknown"][m] for m in feed.LAWS}
    sizes = ""
    if effects["H"] is not None and effects["B"] is not None:
        b = effects["B"]
        sizes = (
            f"Для B уменьшение потери от кривизны на {bp(b['curvature_change']).lstrip('+')} б.п. "
            f"перекрывает изменение первого порядка {bp(b['linear_change'])} б.п., "
            f"давая {bp(b['refinement'])} б.п. к линейному шагу. "
            f"Для H прибавка составляет {bp(effects['H']['refinement'])} б.п. "
            f"Это средние изменения выбранной прогнозной цели при одном бюджете\n\n"
        )
    return f"""# Что дает уточнение одного шага по градиенту

На {choice} датах с выбором уточнение изменило покупки для H на **{counts['H']['changed']} датах**, для B - на **{counts['B']['changed']}**. Собственное отставание линейного шага по численной границе укладывается в δ на {own_yes['H']} датах для H и на {own_yes['B']} для B. Порог δ равен ln(1,005)/12, или {bp(feed.DELTA).lstrip("+")} б.п. месячного логарифма. Сравнение использует собственные прогнозные сценарии каждого пакета

## Пакеты и совместимость

В таблице знаменатель - {choice} дат с выбором. Покупки считаются разными, если хотя бы один номинал различается больше чем на 10⁻¹⁰ входящего счета. Статусы двух последних столбцов идут в порядке YES / NO / UNKNOWN для двух прогнозов вместе. Отставание по своей модели проверяется по численной границе с предусмотренным запасом

{table}

Хотя бы один из двух линейных пакетов H и B получает YES на {either_candidate['linear']['YES']} датах. Среди XH и XB такой кандидат есть на {either_candidate['exact']['YES']} датах. Счетчики YES / NO / UNKNOWN для пар кандидатов составляют {triple(either_candidate['linear'])} и {triple(either_candidate['exact'])} соответственно. Здесь NO относится к двум проверенным пакетам. Переход от B к XB меняет число YES с {counts['B']['linear_status']['YES']} до {counts['B']['exact_status']['YES']}. XB выбирается по своему прогнозу, а допуск зависит еще и от потери по H

На {different} датах XH и XB дают разные покупки. По общему множеству среди этих дат статусы совместимости составляют {triple(status['different'])}, при совпадающих XH и XB - {triple(status['same'])}. Разные количества сами по себе не определяют, есть ли третий пакет с допустимым отставанием от обоих максимумов

## Первый порядок и кривизна

Для замены U на пакет p обозначим через zⱼ относительное изменение конечного капитала в сценарии j. Тогда zⱼ = rⱼᵀ(p − U) / (A + rⱼᵀ(h + U)). Прогнозный выигрыш Δf есть среднее ln(1 + zⱼ). Он равен первому порядку, среднему zⱼ, плюс среднее ln(1 + zⱼ) − zⱼ. Последняя поправка неположительна. На том же бюджете X может уступить линейному пакету в первом порядке и компенсировать это меньшей потерей от кривизны. Разность X минус линейный пакет равна сумме изменений этих двух слагаемых

Таблица дает средние по всем 270 пробам в б.п. месячного прогнозного лог-роста. При точном совпадении покупок вклад в разность равен нулю. UNKNOWN означает подавление при недостаточной опоре самих компонент или восстанавливаемого контраста с опубликованным R154

{split}

{sizes}Линейный шаг L точно оптимален, если он максимизирует линейную форму уже с градиентом в L на том же множестве покупок. Тогда касательная в L ограничивает f(p) сверху значением f(L) для всех допустимых p. Если найдется p с положительной производной в сторону p − L, небольшой переход улучшает цель. Совпадение пакетов в численном допуске само по себе этого условия не доказывает

В вымышленном примере общий бюджет 0,1 начального капитала делится между двумя покупками. Первая дает +100% или −90% с равной вероятностью, вторая - ноль. При доле t бюджета в первой покупке множители равны 1 + 0,1t и 1 − 0,09t. В пропорциональной точке t = 1/2 производная положительна, линейный шаг выбирает t = 1. Произведение множителей равно 1 + 0,01t − 0,009t² и максимально при t = 5/9. Полный шаг проходит максимум и дает меньший лог-рост, чем даже t = 1/2

## Область вывода

Это отдельные пробы разработки США из прежних состояний M. Сохраняются продажи, бюджет покупки, общая стоимость акций и комиссия 10 б.п. на сторону. Выручка текущих продаж недоступна к покупке, сдвиг цены нулевой. XH и XB - численные кандидаты с оценками оптимума, а совместимость включает UNKNOWN при пересечении порога. Результат относится к прогнозу на непрерывных номиналах. Фактический последующий рост, исполнение целых заявок и годовой риск требуют отдельных проверок
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")

    try:
        rows = feed.panel(args.data)
        summary = {
            "result": curvature(rows),
            "diagnostics": additional(rows),
            "decomposition": public_decomposition(rows),
        }
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise SystemExit("STOP - нарушен контракт сигнала или численного расчета") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
