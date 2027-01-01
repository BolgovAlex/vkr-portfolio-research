"""Публичные границы и диагностика оборота R162 Sol 1"""

import argparse
from itertools import combinations
import json
from math import expm1, fsum
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import _all_edges, _effect, feed


MIN_SUPPORT = 5


def _sparse(vector):
    return bool(np.any(vector != 0)) and np.count_nonzero(np.abs(vector) > feed.EPS) < MIN_SUPPORT


def _protected(series, known):
    """Скрыть оценки с редкой опорой и связанные с ними восстановимые разности"""
    known = tuple(np.asarray(v) for v in known)
    values = {key: tuple(np.asarray(v) for v in vectors) for key, vectors in series.items()}

    def rare_pair(a, b):
        return _sparse(a - b) or _sparse(a + b)

    blocked = {
        key for key, vectors in values.items()
        if any(_sparse(v) or any(rare_pair(v, old) for old in known) for v in vectors)
    }
    eligible = tuple(key for key in values if key not in blocked)
    for first, second in combinations(eligible, 2):
        if any(rare_pair(a, b) for a in values[first] for b in values[second]):
            blocked.update((first, second))
    return blocked


def _turn(rows, book, fee, slip, dates):
    dates = set(dates)
    result = []
    for t, row in enumerate(rows):
        point = row["books"][book]["points"][fee, slip if t in dates else 0]
        result.append(point["buys"] + point["sells"])
    return np.asarray(result)


def _anchors(rows):
    """Фиксированные календари, сопоставимые с ранее раскрытыми сводками"""
    log_anchors, turn_anchors = [], []
    dates = tuple(range(len(rows)))
    for fee, slip in feed.RATES:
        base = {book: np.asarray(feed.logs(rows, book, fee, slip)) for book in feed.BOOKS}
        z = {book: np.asarray(_effect(rows, book, fee, slip)) for book in feed.BOOKS}
        for book in feed.BOOKS:
            log_anchors.extend((base[book] + z[book], z[book]))
        for left, right in feed.PAIRS:
            shift = z[left] - z[right]
            log_anchors.extend(((base[left] - base[right]) + shift, shift))
        h, m = (_turn(rows, book, fee, slip, dates) for book in ("H", "M"))
        h0, m0 = (_turn(rows, book, fee, slip, ()) for book in ("H", "M"))
        turn_anchors.extend((h, m, h - m, h - h0, m - m0, (h - h0) - (m - m0)))
    # Нулевой сдвиг повторяется как опора для нескольких режимов
    return tuple({v.tobytes(): v for v in log_anchors}.values()), tuple(
        {v.tobytes(): v for v in turn_anchors}.values()
    )


def sign(value):
    return int(value > feed.TIE) - int(value < -feed.TIE)


def _reach(low, high, threshold):
    if low >= threshold:
        return "all"
    return "some" if high >= threshold else "none"


def _decision(low, high, n):
    threshold = n * feed.DELTA
    return {
        "signs": [sign(low), sign(high)],
        "delta_forward": _reach(low, high, threshold),
        "delta_reverse": _reach(-high, -low, threshold),
    }


def public_report(rows):
    n = len(rows)
    edges = _all_edges(rows)
    logs, turns, decisions, hm_meta = {}, {}, {}, {}
    log_anchors, turn_anchors = _anchors(rows)

    for mode, pairs in edges.items():
        fee, slip = map(int, mode.split("/"))
        decisions[mode] = {}
        for pair, group in pairs.items():
            decisions[mode][pair] = {
                "common": _decision(group["low"].value, group["high"].value, n),
                "independent": _decision(group["independent_low"].value, group["independent_high"].value, n),
            }
            for key, edge in group.items():
                logs[mode, pair, key] = (edge.levels, edge.shift)

        h0, m0 = (_turn(rows, book, fee, slip, ()) for book in ("H", "M"))
        hm_meta[mode] = {}
        for side in ("base", "low", "high"):
            edge = pairs["HM"][side]
            h = _turn(rows, "H", fee, slip, edge.left_dates)
            m = _turn(rows, "M", fee, slip, edge.right_dates)
            logs[mode, side, "H"] = (edge.left_effect,)
            logs[mode, side, "M"] = (edge.right_effect,)
            turns[mode, side, "H"] = (h, h - h0)
            turns[mode, side, "M"] = (m, m - m0)
            turns[mode, side, "gap"] = (h - m, (h - h0) - (m - m0))
            hm_meta[mode][side] = {
                "months": len(edge.left_dates),
                "over_25pp": 12 / n * fsum(h - m) > 0.25,
            }

    log_hidden = _protected(logs, log_anchors)
    turn_hidden = _protected(turns, turn_anchors)
    for mode, pairs in edges.items():
        for pair, group in pairs.items():
            low, high, il, ih = (np.asarray(group[k].shift)
                                 for k in ("low", "high", "independent_low", "independent_high"))
            if _sparse((low - il) + (ih - high)):
                log_hidden.update((mode, pair, k) for k in ("low", "high", "independent_low", "independent_high"))

    result, hm = {}, {}
    for mode, pairs in edges.items():
        result[mode] = {
            pair: {key: edge.value if (mode, pair, key) not in log_hidden else None
                   for key, edge in group.items()}
            for pair, group in pairs.items()
        }
        hm[mode] = {}
        for side, metadata in hm_meta[mode].items():
            hm[mode][side] = dict(metadata, **{
                f"{book}_log": fsum(logs[mode, side, book][0]) if (mode, side, book) not in log_hidden else None
                for book in ("H", "M")
            }, **{
                f"{key}_turn": 12 / n * fsum(turns[mode, side, key][0])
                if (mode, side, key) not in turn_hidden else None
                for key in ("H", "M", "gap")
            })
    return {"result": result, "decisions": decisions, "hm": hm}


def number(value, scale=1, places=4):
    return "UNKNOWN" if value is None else f"{scale * value:.{places}f}".replace(".", ",")


def annual(value, n=270):
    return None if value is None else 100 * expm1(12 * value / n)


def _changes(decisions):
    diffs = []
    names = {1: "+", 0: "0", -1: "−"}
    words = {"all": "всегда", "some": "достижим", "none": "недостижим"}
    fields = (("signs", "знаки краев"), ("delta_forward", "порог для первой книги"),
              ("delta_reverse", "порог для второй книги"))
    for mode, pairs in decisions.items():
        for pair, d in pairs.items():
            common, independent = d["common"], d["independent"]
            for field, label in fields:
                old, new = common[field], independent[field]
                if old == new:
                    continue
                if field == "signs":
                    old, new = ("/".join(names[v] for v in values) for values in (old, new))
                else:
                    old, new = words[old], words[new]
                diffs.append(f"| {mode} | {pair} | {label} | {old} | {new} |")
    return diffs


def section(summary):
    results, decisions, hm = (summary[key] for key in ("result", "decisions", "hm"))
    rows = [
        "| Комиссия/сдвиг, б.п. | Пара | База | Общий минимум | Общий максимум | Раздельный минимум | Раздельный максимум | Лишняя ширина, п.п. |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, pairs in results.items():
        for pair, b in pairs.items():
            base, low, high, il, ih = (annual(b[k]) for k in ("base", "low", "high", "independent_low", "independent_high"))
            extra = None if None in (low, high, il, ih) else (ih - il) - (high - low)
            cells = " | ".join(
                number(v, places=6 if v is not None and abs(abs(v) - 0.5) < 0.00005 else 4)
                for v in (base, low, high, il, ih, extra)
            )
            rows.append(f"| {mode} | {pair} | {cells} |")
    table = "\n".join(rows)

    outside = _changes(decisions)
    sign_changes = sum(d["common"]["signs"] != d["independent"]["signs"]
                       for pairs in decisions.values() for d in pairs.values())
    comparisons = sum(len(pairs) for pairs in decisions.values())
    compare = "\n".join([
        "| Режим | Пара | Критерий | Общий календарь | Раздельные календари |",
        "|---|---|---|---|---|", *outside,
    ]) if outside else "Счетчик изменений вывода равен нулю"

    turnover = [
        "| Режим | Край H/M | Дорогих месяцев | Вклад H, лог. б.п. | Вклад M, лог. б.п. | Оборот H, %/год | Оборот M, %/год | H − M, п.п. | Сверх 25 п.п. |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for mode, cases in hm.items():
        for side, b in cases.items():
            values = [number(b[f"{name}_log"], 10_000) for name in ("H", "M")]
            values.extend(number(b[f"{name}_turn"], 100) for name in ("H", "M", "gap"))
            verdict = "да" if b["over_25pp"] else "нет"
            turnover.append(f"| {mode} | {side} | {b['months']} | " + " | ".join(values) + f" | {verdict} |")
    turnover = "\n".join(turnover)

    main = results["3/10"]["HM"]
    order = decisions["3/10"]["HM"]["common"]
    main_finding = (
        "исторический Келли H сохраняет лидерство над M на любом общем календаре до 27 месяцев"
        if order["signs"][0] == 1 else "нижняя общая граница H/M в пределах ничьей или ниже"
    )
    width = None
    if None not in [main[k] for k in ("independent_low", "low")]:
        width = annual(main["low"]) - annual(main["independent_low"])
    narrow = results["3/25"]["HM"]["independent_high"]
    threshold_note = ""
    if narrow is not None:
        threshold_note = (
            f"Раздельный максимум H/M при 3/25 равен {number(annual(narrow), places=6)}% в год. "
            "Вывод по порогу сделан по неокругленному D"
        )
    stress_gap = hm["3/10"]["low"]["gap_turn"]
    turn_note = ""
    if stress_gap is not None:
        turn_note = (
            f"В основном режиме на общем минимуме H/M оборот H выше на {number(stress_gap, 100)} п.п. "
            f"Исходная разность составляла {number(hm['3/10']['base']['gap_turn'], 100)} п.п. при тех же долях"
        )
    return f"""# Лидерство H и общие месяцы дорогого исполнения

При комиссии 3 б.п. и неблагоприятном смещении 10 б.п. на каждую сторону {main_finding}. Годовой относительный результат на худшем общем календаре составляет {number(annual(main['low']))}%, на худших раздельных календарях - {number(annual(main['independent_low']))}%. Раздельный минимум ниже на {number(width)} п.п. в год

## Почему границы достигаются

Для книги i изменение логарифма капитала на дорогой дате t равно zᵢₜ = ln(Aᵢₜ(s)/Aᵢₜ(0)). Доли после затрат закреплены. Масштаб капитала сокращается при переходе к следующим весам, поэтому эффект выбранных дат складывается в логарифмах. Для общего календаря L разность D равна исходной D₀ плюс сумма zᵢₜ − zⱼₜ по t из L. Нижняя граница достигается на не более чем 27 самых отрицательных вкладах, верхняя - на самых положительных. При равных вкладах выбирается ранняя дата. Суммы проверены прямым накоплением по достигающим календарям

Раздельный сценарий дает каждой книге свой бюджет до 27 дат. Тогда для минимума отдельно минимизируется вклад первой книги и максимизируется вклад второй. Для верхней границы направления обратны. Поэтому раздельные границы охватывают общие. В вымышленном примере при бюджете в одну дату обе книги имеют вклады -0,03 и -0,01 на одних и тех же двух датах. При исходном D₀ = 0,01 общие границы обе равны 0,01. Раздельные границы равны -0,02 и +0,04, потому что одна из книг может получить дорогую дату, а другая сохранить исходные цены

## Порядок и практический порог

Значения в таблице выражены в процентах в год как 100 × (exp(12D/270) − 1). Лишняя ширина - раздельная ширина минус общая, в процентных пунктах. UNKNOWN означает подавление числа при недостаточной опоре самого значения или восстанавливаемого контраста

{table}

Раздельные календари меняют знаки краев в {sign_changes} из {comparisons} парных режимов. Статус порога меняется в {len(outside) - sign_changes} направленных сравнениях. Знаки относятся к двум достигаемым краям. Ноль означает, что край находится в полосе ничьей ±10⁻⁸ логарифма. Порог 0,5% в год считается отдельно в пользу первой и второй книги. «Достижим» означает, что условие выполняется хотя бы на одном календаре. «Всегда» означает выполнение на всех допустимых календарях

{compare}

{threshold_note}

## Вклады и оборот на краях H/M

Вклад каждой книги - сумма ее z на выбранных датах. Изменение D равно вкладу H минус вклад M. Годовой оборот равен 12/270 от суммы покупок и продаж по исходным отметкам, нормированных на капитал книги перед каждой ребалансировкой. Метка 25 п.п. проверяет превышение оборота H над M по отдельному критерию S01

{turnover}

{turn_note}

Таблица оборота относится к конкретным календарям минимума и максимума D и к исходным ценам. Для экстремума самого оборота понадобилось бы выбирать даты по его собственному вкладу. Дорогой месяц означает смещение цены покупки вверх и цены продажи вниз, в основном режиме на 0,10% на каждую сторону, при комиссии от измененной цены

## Область вывода

Это стресс закрепленных дробных долей на 270 переходах разработки США с полным условным зачетом выручки. Границы характеризуют модель расходов при бюджете до 27 месяцев. Частота дорогого исполнения, выполнимость целых заявок и годовой риск остаются UNKNOWN. Превышение порога роста или соблюдение ограничения оборота здесь не устанавливает результат проверки S01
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
        summary = public_report(rows)
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - не выполнен контракт входа или накопления") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
