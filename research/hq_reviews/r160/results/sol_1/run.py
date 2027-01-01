"""Открытый расчет R160 Sol 1 на шести случаях TEST"""

import argparse
from decimal import Decimal
import json
from math import log1p
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import _baseline, _metrics, _result, _with_proceeds, feed


def money(candidate):
    if candidate is None:
        return None
    p = candidate.order
    return dict(free=p.free, non_stock_share=(p.nav - p.stock) / p.nav)


def cap_witness(s):
    q = (2, *s.qty[1:])
    p = feed.order(s, q)
    return dict(q=q, nav=s.nav, after=p.nav, largest=p.largest, free=p.free,
                before_caps=10 * p.largest <= s.nav and 5 * p.stock <= 4 * s.nav,
                after_caps=10 * p.largest <= p.nav and 5 * p.stock <= 4 * p.nav)


def report(cases):
    answer, diagnostics = {}, {}
    for s in cases:
        count, leaders = _baseline(s)
        answer[s.name] = _result(s, count, leaders)
        credit_count, credit_leaders = _with_proceeds(s)
        credit_result = _result(s, credit_count, credit_leaders)
        diagnostics[s.name] = {
            "initial_q": s.qty,
            "m_money": money(leaders.get("M")),
            "separate": {
                name: dict(_metrics(s, leaders[name], leaders), **money(leaders[name]))
                for name in ("H", "B") if name in leaders
            },
            "immediate": {
                "result": credit_result,
                "money": money(credit_leaders.get("M")),
                "new_feasible": credit_count - count,
                "changed": credit_result["q"] != answer[s.name]["q"],
            },
        }
        if s.name == "edge":
            diagnostics[s.name]["cap_example"] = cap_witness(s)
    return {"result": answer, "diagnostics": diagnostics}


def number(n, places=5):
    return f"{n:.{places}f}".replace(".", ",")


def usd(n):
    return number(Decimal(n) / feed.USD, 4)


def qstr(q):
    return "(" + ", ".join(map(str, q)) + ")" if q is not None else "EMPTY"


def section(result):
    base = result["result"]
    diagnostics = result["diagnostics"]
    balance = [
        "| Случай | Начальные количества | M | H | B |",
        "|---|---|---|---|---|",
    ]
    criteria = [
        "| Случай | Цель | Свободно, USD | Без акций, % NAV | Среднее H, б.п. | Дисперсия H, %² | Потеря H, б.п. | Потеря B, б.п. | Обе полосы |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    credit = [
        "| Случай | Пакетов до | При зачете | Новых | M при зачете | Цель меняется | Оценка M при зачете, б.п. |",
        "|---|---:|---:|---:|---|---|---:|",
    ]
    for name, m in base.items():
        diag = diagnostics[name]
        h = diag["separate"].get("H")
        b = diag["separate"].get("B")
        immediate = diag["immediate"]
        balance.append(
            f"| {name} | {qstr(diag['initial_q'])} | {qstr(m['q'])} | "
            f"{qstr(h['q'] if h else None)} | {qstr(b['q'] if b else None)} |"
        )
        for label, item, cash in (("M", m, diag["m_money"]), ("H", h, h), ("B", b, b)):
            if item is None or cash is None:
                continue
            passes = "да" if item["within"] else "нет"
            criteria.append(
                f"| {name} | {label} | {usd(cash['free'])} | {number(100 * cash['non_stock_share'], 3)} | "
                f"{number(item['mean_bp'])} | {number(10_000 * item['variance'])} | "
                f"{number(item['loss_h_bp'])} | {number(item['loss_b_bp'])} | {passes} |"
            )
        other = immediate["result"]
        changed = "да" if immediate["changed"] else "нет"
        score = number(other["score_bp"]) if other["score_bp"] is not None else "EMPTY"
        credit.append(
            f"| {name} | {m['feasible']} | {other['feasible']} | {immediate['new_feasible']} | "
            f"{qstr(other['q'])} | {changed} | {score} |"
        )

    balance = "\n".join(balance)
    criteria = "\n".join(criteria)
    credit = "\n".join(credit)
    eligible = [name for name, m in base.items() if m["within"]]
    differs_h = sum(m["q"] != diagnostics[name]["separate"]["H"]["q"]
                    for name, m in base.items() if diagnostics[name]["separate"])
    differs_b = sum(d["separate"]["H"]["q"] != d["separate"]["B"]["q"]
                    for d in diagnostics.values() if d["separate"])
    changes = [name for name, d in diagnostics.items() if d["immediate"]["changed"]]
    delta_bp = 10_000 * log1p(1 / 200) / 12
    edge = diagnostics["edge"]["cap_example"]
    rotate_m = base["rotate"]
    rotate_h = diagnostics["rotate"]["separate"]["H"]
    delayed = diagnostics["delayed"]["immediate"]
    return f"""# Марковиц и Келли на одних целых портфелях

Ориентир Марковица M проходит обе прогнозные полосы в **{len(eligible)} из {len(base)} случаев TEST** ({', '.join(eligible) or 'ни в одном'}). Его количества отличаются от раздельного максимума Келли на H в {differs_h} случаях. Смена прогноза при неизменной логарифмической цели меняет количества между H и B в {differs_b} случаях. Число случаев, где немедленный зачет чистой выручки меняет цель M, - {len(changes)} ({', '.join(changes) or 'ни в одном'})

## Точный критерий на общем множестве

Для каждого целого пакета берем одно и то же начальное V, 12 сценарных стоимостей Wⱼ по H и чистые изменения xⱼ = Wⱼ − V. Пусть n = 12, S = Σxⱼ, D = nΣxⱼ² − S². Средняя чистая доходность равна S/(nV), дисперсия с делением на n равна D/(n²V²). При коэффициенте риска 3 критерий Марковица имеет числитель 2nVS − 3D и положительный знаменатель 2n²V². Знаменатель общий для пакетов данного сигнала, поэтому сравниваются целые числители. Равный критерий разрешается меньшим оборотом по отметкам и затем лексикографически по количествам

Отдельные максимумы H и B получены по произведениям своих 12 стоимостей на том же финансово допустимом множестве. Отставание в б.п. есть 10000 ln(P*/P)/12. Допуск {number(delta_bp, 8)} б.п. проверяется отдельно в каждой модели целым неравенством 200P* ≤ 201P, включая равенство. Оценка M остается самостоятельным ориентиром

## Количества, деньги и сценарные моменты

Количество указано в порядке U1…U9. Сравнение M с H меняет только целевую функцию. Сравнение H с B сохраняет логарифмическую цель и меняет сценарии

{balance}

Среднее и дисперсия всех пакетов в таблице измерены по H при комиссии 10 б.п. от цены сделки и неблагоприятном сдвиге цены 10 б.п. на каждой стороне. Неакционная доля включает свободную кассу, незачисленную выручку и признанные права. Свободно к расходованию только отдельно указанное поле

{criteria}

На rotate пакет M по сравнению с H снижает среднее по H с {number(rotate_h['mean_bp'], 3)} до {number(rotate_m['mean_bp'], 3)} б.п. и дисперсию с {number(10_000 * rotate_h['variance'], 3)} до {number(10_000 * rotate_m['variance'], 3)} %². Раздельные максимумы H и B здесь выбирают одинаковые количества. При этом потеря M по H равна {number(rotate_m['loss_h_bp'], 3)} б.п. и укладывается в допуск, а по B составляет {number(rotate_m['loss_b_bp'], 3)} б.п. и превышает его. На conflict M совпадает с H, а изменение прогноза при той же логарифмической цели переключает пакет на другой набор выпусков. Потеря M по B достигает {number(base['conflict']['loss_b_bp'], 3)} б.п.

## Касса и граница веса

В основном варианте покупки оплачиваются свободными деньгами. В отдельной диагностике к ним прибавлена только чистая выручка текущих продаж. Прежняя ожидаемая выручка и права сохраняют оценку и срок. Суммарная стоимость счета после сделки остается прежней для каждого заданного пакета, поскольку зачет меняет доступность уже учтенных денег. Прочие условия допуска и целевая функция те же

{credit}

На delayed зачет текущей чистой выручки добавляет {delayed['new_feasible']} пакетов. Оценка M растет с {number(base['delayed']['score_bp'], 3)} до {number(delayed['result']['score_bp'], 3)} б.п., а новый состав совпадает с M на rotate. Раздельные максимумы в кассовой диагностике пересчитаны на расширенном множестве

В случае edge пакет {qstr(edge['q'])} держит один выпуск стоимостью {usd(edge['largest'])} USD. От исходных {usd(edge['nav'])} USD это ровно 10%. После издержек капитал равен {usd(edge['after'])} USD, поэтому тот же выпуск превышает 10%. Пакет исключается в обоих кассовых режимах

Шесть случаев TEST иллюстрируют свойства конечной задачи при заданных сценариях, цене и тарифе. Доли и количества вычисляются отдельно на каждом сигнале. Сравнение по реализованному росту, рыночная частота результатов и годовой риск остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")
    try:
        result = report(feed.cases())
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует вход TEST") from None
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise SystemExit("STOP - не выполнен контракт TEST или бюджета перебора") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")


if __name__ == "__main__":
    main()
