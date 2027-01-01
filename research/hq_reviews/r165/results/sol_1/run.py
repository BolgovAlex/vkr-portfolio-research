"""Открытые счетчики округления R165 Sol 1"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import STATUS, _summaries, feed


def lines(rows):
    return "\n".join(rows)


def section(summary):
    counts, extra = summary["result"], summary["diagnostics"]
    details = extra["rounding"]
    coverage = [
        "| Книга | IDLE | STOP | EXIT | PARTIAL | FULL | Исправлены веса PARTIAL | Исправлены веса FULL |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    table = [
        "| Книга | Статус | Капитал | n | STEP > SAFE | FLOOR > SAFE | FLOOR отклонен | Направление | Только направление | Касса | 10% | 80% | FLOOR ≠ STEP при обоих допусках | Разный состав |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    factors = [
        "| Книга | Статус | Капитал | Комиссия продаж выросла | Комиссия покупок снизилась | Отложенная оплата снизилась до округления первой части | Часть оплаты перенесена округлением | B < A | B = A | B > A |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    sensitivity = [
        "| Книга | Статус | FLOOR восстановлен | FLOOR потерял допуск | У STEP появился прирост к SAFE | У STEP исчез прирост к SAFE |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for book, states in counts.items():
        coverage.append(f"| {book} | " + " | ".join(str(extra["coverage"][book][s]) for s in STATUS) +
                        f" | {extra['clipped'][book]['PARTIAL']} | {extra['clipped'][book]['FULL']} |")
        for status, sizes in states.items():
            for size, data in sizes.items():
                d = details[book][status][size]
                values = (data["n"], data["more_safe"], d["floor_more_safe"], data["rejected"], d["direction"],
                          d["direction_only"], d["cash"], data["issue"], data["stocks"],
                          data["changed"], d["composition_changed"])
                table.append(f"| {book} | {status} | {size} | " + " | ".join(map(str, values)) + " |")
                f = [d[key] for key in ("sales_fee_added", "buy_fee_saved", "deferred_cost_saved",
                                       "first_rounding_cost", "capital_lower", "capital_equal", "capital_higher")]
                factors.append(f"| {book} | {status} | {size} | " + " | ".join(map(str, f)) + " |")
            delta = extra["capital_switches"][book][status]
            sensitivity.append(f"| {book} | {status} | " + " | ".join(map(str, delta.values())) + " |")

    h, m, b = (counts[book]["FULL"]["V"] for book in ("H", "M", "B"))
    main_coverage = "UNKNOWN при пустой полной группе" if any(item["n"] == 0 for item in (h, m)) else (
        f"В основных книгах H и M STEP добавляет акции к SAFE в {h['more_safe']} и {m['more_safe']} полных пробах соответственно"
    )
    clipped_full = sum(group["FULL"] for group in extra["clipped"].values())
    clipped_partial = sum(group["PARTIAL"] for group in extra["clipped"].values())
    total_full = sum(group["FULL"] for group in extra["coverage"].values())
    total_partial = sum(group["PARTIAL"] for group in extra["coverage"].values())
    differences = [
        (book, status, size, data["changed"], details[book][status][size]["composition_changed"])
        for book, states in counts.items() for status, sizes in states.items()
        for size, data in sizes.items() if data["changed"]
    ]
    difference_note = f"Число групп с различиями допустимых FLOOR и STEP - {len(differences)}"
    if len(differences) == 1:
        book, status, size, changed, composition = differences[0]
        difference_note = (
            f"Единственная группа с расхождением - {book}, {status}, капитал {size}. "
            f"Число проб с разными количествами - {changed}, с разным составом - {composition}"
        )
    return rf"""# Почему округление дробной цели может менять допуск

На исходном капитале FLOOR отклонен в **{h['rejected']} из {h['n']}** полных проб H, **{m['rejected']} из {m['n']}** у M и **{b['rejected']} из {b['n']}** у B. {main_coverage}

## Покрытие входов

По каждой книге 106 сигналов США. FULL означает наличие всех нужных условных отметок, PARTIAL - пропуск цены только у новой положительной цели. STOP означает отсутствие цены у прежней положительной позиции. IDLE сохраняет отсутствие исходного решения, EXIT - нулевой целевой портфель. Основной знаменатель ограничен FULL на исходном V. PARTIAL рассчитывается отдельно по известной части, сохраняя исходный капитал в знаменателе. Флаг коррекции численного выхода за границы весов доступен у FULL и PARTIAL

{lines(coverage)}

Исходные веса скорректированы в {clipped_full} из {total_full} полных и {clipped_partial} из {total_partial} частичных проб. Счетчик относится к нормировке весов перед формированием пакетов

## Из чего получается разность A − B

Пусть A - точный масштаб дробного SPLIT, B - капитал после исполнения FLOOR по предельной цене. Номиналы одной акции zᵢ заданы в долях входящего счета. Остаток округления εᵢ = A wᵢ − qᵢ zᵢ принадлежит [0, zᵢ). При неизменных целых входящих остатках округление снижает покупки на ΔP ≥ 0 и увеличивает продажи на ΔS ≥ 0. Сумма ΔP + ΔS равна сумме εᵢ. Обязательные выходы одинаковы

Пусть D_A и D_I - отложенная оплата с комиссией, если первая часть могла бы быть дробной, для непрерывных и целых итоговых позиций соответственно. При кассе C и номинале покупок P такая оплата равна max(0, (1+f)P−C). Поэтому D_A ≥ D_I. Округление первой части переносит на вторую дополнительную оплату η = min(C,(1+f)P) − (1+f)P₁ ≥ 0 для целевого целого пакета

$$
A-B = f\Delta S - f\Delta P - s(D_A-D_I) + s\eta.
$$

Комиссия от добавленных продаж и надбавка на перенесенную оплату снижают B. Экономия комиссии на покупках и снижение базовой отложенной оплаты повышают B. Все четыре составляющие и их тождество проверяются точно

По выпуску с wᵢ > 0 условие qᵢzᵢ ≤ B wᵢ равносильно A−B ≤ εᵢ/wᵢ. Нарушение хотя бы одного направления возникает ровно тогда, когда A−B больше минимума этих запасов. При равенстве граница соблюдается. Выпуск с wᵢ = 0 имеет нулевую цель. Пределы 10% на выпуск и 80% на акции проверяются отдельно при том же B

Округление первой части вниз сохраняет ее оплату из исходной кассы. После полного зачисления остаток равен B − Σqᵢzᵢ. Продажи по отметкам не превышают входящую стоимость, а покупки и итоговые акции не превышают 80% этой стоимости. Поэтому B ≥ 1−1,8f−0,8s(1+f) > 0,8 и касса после второй покупки положительна в заданной модели

## Допуск, количества и состав

Строки сравнивают пакеты только внутри одного сигнала и размера счета. «Только направление» означает сохранение денег и общих пределов 10% и 80% при нарушении заданной целевой доли. «Разный состав» означает различие множества положительных позиций у допустимых FLOOR и STEP. Прочие различия между допустимыми пакетами затрагивают только количество в тех же выпусках

{lines(table)}

{difference_note}

Следующие счетчики показывают механизм изменения капитала. В одной пробе могут одновременно сработать несколько составляющих. Снижение B относительно A приводит к отказу при превышении запаса направления

{lines(factors)}

## Чувствительность к капиталу

Переход с условного капитала 10 000 на 100 000 USD сравнивается на тех же строках. Векторы в разных размерах не приравниваются по количеству, сравниваются их статусы и признак прироста STEP к SAFE. Цена акции в долях V, округленные входящие остатки и обе части покупки меняются одновременно. Дискретные пороги делают проверку допуска зависимой от конкретной строки

{lines(sensitivity)}

## Искусственная граница

Возьмем два выпуска с номиналом одной акции 0,099 и 0,05 от входящего счета, старыми количествами 1 и 3 и обязательным выходом 0,10. Дробные цели по отметкам равны 0,099 и 0,075. Непрерывная продажа на 0,175 учитывает выход, поэтому при комиссии 0,10% A = 0,999825. Направление зададим делением целевых номиналов на A. Округление меняет количество второго выпуска с 1,5 до 1. Первый выпуск сохраняет одну акцию. Дополнительная продажа на 0,025 снижает B до 0,999800, и первая позиция превышает свое направление. Общие лимиты 10% и 80% и денежные проверки в этом примере соблюдаются

Проверка относится к условным сигнальным отметкам, заданным целевым весам и полному зачислению чистой выручки перед второй покупкой по предельной цене. Индексы выпусков используются в пределах одной строки. Фактическая доступность цены, исполнение, последующая доходность и годовой риск остаются UNKNOWN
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
        result, diagnostics = _summaries(rows)
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - нарушен контракт входа или точная проверка FLOOR") from None

    summary = {"result": result, "diagnostics": diagnostics}
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
