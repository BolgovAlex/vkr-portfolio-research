"""Открытые счетчики препятствий при заморозке позиций"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import _summaries, feed


def section(summary):
    counts, diagnostics, relaxed = (summary[key] for key in ("result", "diagnostics", "relaxation"))
    primary = str(feed.PRIMARY)
    h, m, b = (relaxed[book][primary] for book in ("H", "M", "B"))
    if any(counts[book]["LIMIT"][primary]["n"] == 0 for book in ("H", "M")):
        hypothesis = "имеет статус UNKNOWN"
    else:
        hypothesis = "подтверждается" if h["actions"] and m["actions"] else "не подтверждается"
    table = [
        "| Книга | Режим | Переоценка, б.п. | n | Допуски | Действия | Покупки | Структурный отказ | Остальные отказы пакета | Замороженные | Все акции |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    limits = [
        "| Книга | Переоценка, б.п. | Только LIMIT | Среди них действия | Покупки | Достаточно снять одну цель | Из них действия | Покупки | Есть нарушенная нулевая цель | Достаточно снять одну нулевую цель |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for book, modes in counts.items():
        for mode, levels in modes.items():
            for bp, data in levels.items():
                extra = diagnostics[book][mode][bp]
                values = (data["n"], data["passed"], data["actions"], data["buys"], data["impossible"],
                          extra["candidate_only"], data["frozen"], data["stocks"])
                table.append(f"| {book} | {mode} | {bp} | " + " | ".join(map(str, values)) + " |")
        for bp, data in relaxed[book].items():
            limits.append(f"| {book} | {bp} | " + " | ".join(map(str, data.values())) + " |")
    table = "\n".join(table)
    limits = "\n".join(limits)
    remaining = {book: diagnostics[book]["LIMIT"][primary]["candidate_only"] for book in feed.BOOKS}
    structural = {book: counts[book]["LIMIT"][primary]["impossible"] for book in feed.BOOKS}
    hard_note = (
        f"В основном режиме по LIMIT структурно невозможны {structural['H']} проб у H, {structural['M']} у M и {structural['B']} у B. "
        f"Остальных отказов по LIMIT - {remaining['H']} у H, {remaining['M']} у M и {remaining['B']} у B"
    )

    return rf"""# Какие отказы нельзя исправить изменением известной части

При переоценке ±1% LIMIT добавляет к TARGET **{h['actions']} действий у H, {m['actions']} у M и {b['actions']} у B** на одном и том же заранее рассчитанном пакете. Условие хотя бы одного дополнительного действия у обеих основных книг {hypothesis}. Снять только одну границу замороженной бумаги достаточно для {h['one']} пакетов у H, {m['one']} у M и {b['one']} у B среди пакетов, принятых только по LIMIT

## Необходимая граница без расходов

Пусть cⱼ - верхний номинал замороженной позиции, U - сумма верхних номиналов, K - итоговый номинал известных акций. Капитал после расходов до переоценки равен B₀. Позиция j может стоить uⱼ(1+rⱼ) при 0 ≤ uⱼ ≤ cⱼ и −h ≤ rⱼ ≤ h. После переоценки капитал равен B₀ + Σuⱼrⱼ. Для ограничения одной бумаги α равно ее цели в TARGET или 10% в LIMIT

Наихудшая проверка одной бумаги получается при uⱼ = cⱼ, росте этой бумаги на h и падении остальных замороженных на h при их верхних номиналах. Коэффициенты при uⱼrⱼ и при остальных uᵢrᵢ имеют разные знаки, поскольку 0 ≤ α ≤ 0,1. Условие имеет вид

$$
c_j + h[(1-\alpha)c_j + \alpha(U-c_j)] \le \alpha B_0.
$$

Для суммарных акций при каждом замороженном номинале коэффициент переоценки равен 1−0,8 = 0,2. Худший случай для этого ограничения - рост всех замороженных позиций при их верхних номиналах. Получаем

$$
K+(1+0{{,}}2h)U \le 0{{,}}8B_0.
$$

Обе проверки становятся наиболее мягкими при B₀ = 1 и K = 0. Любой пакет имеет B₀ ≤ 1 из-за неотрицательных затрат и K ≥ 0. Если хотя бы одно неравенство нарушено даже в этой предельной проверке, изменение известных заявок его не устранит. Равенство допустимо. Прохождение предельной проверки оставляет вопрос о существовании другого допустимого пакета открытым

## Отказы и действия

Каждый знаменатель содержит все остановки книги из R165. За действие считаем покупку или продажу на известном выпуске внутри состава. Допуск пустого пакета учитывается отдельно от действия. «Замороженные» и «Все акции» - фактические нарушения пакета по соответствующим ограничениям, они могут пересекаться. «Структурный отказ» - объединение нарушений двух необходимых проверок. Остальные отказы относятся к заданному пакету, и вопрос о другом пакете остается открытым

{table}

{hard_note}

## Снятие границы одной бумаги

LIMIT и TARGET проверяют одну и ту же кассу, известные целевые доли и общий лимит 80%. Поэтому у пакета, принятого только по LIMIT, все нарушенные цели относятся к замороженным бумагам. Замена ровно одной такой цели на 10% позволяет сохранить все остальные цели тогда и только тогда, когда нарушена ровно одна. Нулевая цель при положительной верхней границе номинала требует разрешения оставить позицию. Такие пакеты остаются частичным управлением с отступлением от цели

При ±1% нарушенная нулевая цель встречается в {h['zero_target']} случаях у H, {m['zero_target']} у M и {b['zero_target']} у B среди пакетов, принятых только по LIMIT

{limits}

## Искусственное касание

На вымышленном счете верхний номинал одной замороженной бумаги равен 0,10, ее цель тоже 0,10. При нулевой переоценке и отсутствии расходов она касается границы. Если продать одну известную акцию номиналом 0,05, модельная комиссия 0,001 уменьшает капитал до 0,99995. Замороженный верх 0,10 превышает 10% нового капитала, хотя структурная проверка без расходов проходила. При h = 1% номинал 0,101 превышает 10% от 1,001 уже без расходов, поэтому отказ становится структурным

## Область вывода

Для каждой строки использован неподвижный пакет под 1%, проверенный на пяти уровнях независимой относительной переоценки. Верхние номиналы заданы условиями модели. Вывод ограничен условной проверкой завершения заявок по известным бумагам при полной выплате выручки перед второй покупкой. Фактическая цена, количество замороженных бумаг, исполнение и последующая доходность остаются UNKNOWN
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
        result, diagnostics, relaxation = _summaries(rows, detail=True)
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - нарушен контракт входа или проверка препятствия") from None

    summary = {"result": result, "diagnostics": diagnostics, "relaxation": relaxation}
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
