"""Материал о стадиях контроля и расхождении решений на TEST."""

from decimal import Decimal
from fractions import Fraction


def decimal(value, places=2):
    if value is None:
        return "UNKNOWN"
    exact = Fraction(value)
    dec = Decimal(exact.numerator) / Decimal(exact.denominator)
    return f"{dec:,.{places}f}".replace(",", " ").replace(".", ",")


def usd(micro, places=2):
    return decimal(Fraction(micro, 1_000_000), places)


def slack(raw, places=2):
    return decimal(Fraction(raw, 10_000_000), places)


def pct(value):
    return f"{decimal(100 * value)}%" if value is not None else "UNKNOWN"


def gate_table(result):
    return "\n".join(
        f'| {gate} | {decimal(stages["old"]["steps"], 0)}'
        f' | {decimal(stages["old"]["union"], 0)} | {decimal(stages["before_rights"]["union"], 0)}'
        f' | {decimal(stages["trade"]["union"], 0)} | {decimal(stages["close"]["union"], 0)} |'
        for gate, stages in result["by_gate"].items()
    )


def pair_table(rows):
    fields = ("first_initial_diff", "first_conditional_diff", "first_sent_diff",
              "first_filled_diff", "first_end_state_diff", "first_changed_next_step")
    return "\n".join(
        f'| {row["model"]} | {row["lower_budget"]} → {row["higher_budget"]} | {row["same_inputs"]}'
        + "".join(f' | {row[key] if row[key] is not None else ""}' for key in fields) + " |"
        for row in rows if row["group"] == "ALL_INPUTS"
    )


def example_text(group, ledger):
    same = group["first_examples"]["same_input_first_sent"]
    other = group["first_examples"]["divergences_first_fewer_conditional"]
    a = ledger[(same["model"], same["lower_budget"], same["step"])]
    b = ledger[(same["model"], same["higher_budget"], same["step"])]
    return f"""
У {same["model"]} на шаге {same["step"]} бюджеты {same["lower_budget"]} и {same["higher_budget"]} еще имеют одинаковые позиции, отметки и открывающую кассу {usd(same["lower_opening_micro"])} USD. При бюджете {same["lower_budget"]} получен {same["lower_gate"]} и покупки не выпущены. При {same["higher_budget"]} получен {same["higher_gate"]}, выпущено {decimal(same["higher_sent_buys"], 0)} акций, исполнено {decimal(same["higher_filled_buys"], 0)}. Сразу после сделок запас 10% составляет {slack(a["before_rights10"], 7)} и {slack(b["before_rights10"], 7)} USD соответственно. Оба исхода укладываются в лимит. Конечная касса становится {usd(a["cash"])} и {usd(b["cash"])} USD, и следующие сигналы уже используют разные остатки

У тех же вариантов {other["model"]} на шаге {other["step"]} касса перед решением {usd(other["lower_opening_micro"])} и {usd(other["higher_opening_micro"])} USD. Условные количества равны {decimal(other["lower_conditional"], 0)} и {decimal(other["higher_conditional"], 0)}. В обоих случаях SALE_FAILED и выпущено ноль покупок. Меньшее условное количество здесь получено на другом входном состоянии. [Строки двух примеров](budget_examples.csv)
"""


def chapter(phases, budget, tables, ledger):
    rights, mark = (phases["transitions"][x] for x in ("RIGHTS", "MARK"))
    repair = phases["rights_recovery_first"]
    longest = phases["longest_union"]["close"]
    biggest80, biggest10 = (phases["greatest_usd"][c] for c in ("80", "10"))
    bps80, bps10 = (phases["greatest_bps"][c] for c in ("80", "10"))
    guarantees = phases["guarantee"]
    all_pairs, same, other = (budget[name] for name in ("all_pairs", "same_inputs", "different_inputs"))
    past = phases["previous"]
    match = next(r for r in tables["versus_previous"] if r["model"] == "B" and r["budget"] == "ALL"
                 and r["phase"] == "close" and r["cause"] == "union")
    return rf"""# Лимиты на связанных счетах TEST

## Стадии измерения

Для запаса общего лимита используется s80=8V−10S, где V - стоимость счета данной стадии, S - стоимость всех акций. Для индивидуального лимита s10=V−10maxᵢSᵢ. Отрицательный запас означает превышение, ноль допустим. Если отрицательны оба запаса, в объединении это одно превышение

Стоимость сразу после сделок по сигнальным отметкам равна исходному NAV за вычетом комиссии и знакового проскальзывания. Начисленные права E увеличивают стоимость на E и добавляют 8E к s80, E к s10 при прежней оценке акций. Далее отдельная переоценка меняет и стоимость счета, и величины позиций. Дефицит по лимиту в USD равен max(0,−s)/10⁷, в базисных пунктах - 1 000max(0,−s)/V, когда V записан в миллионных USD. Сравнение с гарантией относится только к ADMITTED сразу после сделок до новых прав. [Определения стадий](../../../CONTRACT.md)

| Исход допуска | Шагов | До сделки | После сделок до прав | С правами по отметкам | На закрытии |
| --- | ---: | ---: | ---: | ---: | ---: |
{gate_table(phases)}

На {decimal(guarantees["checked"], 0)} шагах ADMITTED ни один лимит сразу после сделок не превышен. Наименьшая разница фактического запаса TEST с его гарантией равна {slack(guarantees["min80"], 7)} USD для 80% и {slack(guarantees["min10"], 7)} USD для 10%. На закрытии превышение найдено в {decimal(phases["revaluation_entered_admitted"], 0)} из этих же шагов, или {pct(phases["admitted_close_share"])}. При SALE_FAILED и NO_GUARANTEE покупки блокируются. В {phases["by_gate"]["SALE_FAILED"]["before_rights"]["pass"]} и {decimal(phases["by_gate"]["NO_GUARANTEE"]["before_rights"]["pass"], 0)} таких шагах соответственно фактический исход после продаж уложился в оба лимита. Одновременных превышений двух лимитов в 12 новых цепочках нет. [Счетчики по стадиям и причинам](phase_counts.csv) [Проверка гарантий](guarantees.csv)

## Когда превышение появляется и исчезает

Начисление прав снимает {rights["cleared_union"]} превышения, все по индивидуальному лимиту. Новых превышений при начислении нет. При переоценке {decimal(mark["entered_union"], 0)} шага переходят от соблюдения обоих лимитов к превышению. Еще {mark["cleared_union"]} переходят обратно. На шаге {repair["model"]}/{repair["budget"]}/{repair["step"]} в группе {repair["gate"]} права на {usd(repair["earned_micro"])} USD подняли запас 10% с {slack(repair["old10"], 7)} до {slack(repair["new10"], 7)} USD. [Переходы по стадиям](transitions.csv) [Шаги изменения категории](phase_events.csv)

Самая длинная серия превышений на закрытии состоит из {longest["longest"]} последовательных шагов у {longest["model"]}/{longest["budget"]}, с {longest["start"]} по {longest["end"]} включительно. Такой же ряд виден перед решениями на следующих шагах, поскольку у {decimal(phases["close_to_old_equal"], 0)} из {decimal(phases["close_to_old_checked"], 0)} соседних пар запасы и NAV закрытия совпали со следующей исходной оценкой. На стадии до прав максимальная длина серии равна {phases["longest_union"]["before_rights"]["longest"]}

Максимальный дефицит 80% равен {decimal(biggest80["value"])} USD у {biggest80["model"]}/{biggest80["budget"]} перед сделкой на шаге {biggest80["step"]}. Это также максимум относительно NAV этой стадии, {decimal(bps80["value"], 4)} б.п. Дефицит 10% в USD максимален у {biggest10["model"]}/{biggest10["budget"]} перед сделкой на шаге {biggest10["step"]}, {decimal(biggest10["value"])} USD. Максимум в базисных пунктах находится у {bps10["model"]}/{bps10["budget"]} перед сделкой на шаге {bps10["step"]}, {decimal(bps10["value"], 4)} б.п. Максимумы в USD и базисных пунктах рассчитаны отдельно на собственных NAV соответствующих стадий. [Дефициты и серии](extrema.csv)

В прежних отдельных цепочках NEXT количество превышений на закрытии равно {past["H"]["close"]}, {past["B"]["close"]} и {past["M"]["close"]} для H, B и M. На одних шагах у B/ALL и прежнего B превышение на закрытии было общим {match["both"]} раз, только в B/ALL {match["new_only"]}, только в прежнем B {match["previous_only"]}. Сравнение также выполнено перед сделкой и после начисления прав. Опубликованная стадия до прав в прежнем NEXT отсутствует, сопоставление для нее UNKNOWN. [Парное сопоставление с прежним NEXT](versus_previous.csv)

## Расхождения соседних бюджетов

Для пары на одном шаге совпадение входа означает равные ненулевые остатки, все опубликованные отметки пакета и открывающую кассу. Состояние после шага включает конечные позиции с отметками закрытия, кассу и требования по каждому выпуску и типу. Для следующего сигнала сравниваются остатки, отметки закрытия и касса с погашенными требованиями. Подача сравнивается по ключу, размеру и лимиту, исполнение по ключу, размеру и цене. Условные покупки считаются, когда есть гарантия. У выпущенных покупок после отказа размер известен и равен нулю

| Метод | Соседние бюджеты | Совпало входов | Первые разные исходные подачи | Условные покупки | Выпущенные подачи | Исполнения | Конечное состояние | Первый следующий шаг |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{pair_table(tables["budget_pairs"])}

Из {decimal(all_pairs["steps"], 0)} сравнений вход одинаков в {same["steps"]}. В этой группе нет случаев сокращения условного числа акций при двух доступных решениях или меньшего числа выпущенных покупок при увеличении бюджета. В {same["steps"] - same["comparable_conditional"]} сравнениях из этой группы хотя бы у одной стороны условное количество отсутствует. При разных входах на {decimal(other["comparable_conditional"], 0)} сравнениях с определенным условным количеством у обоих вариантов больший бюджет связан с меньшим количеством в {decimal(other["fewer_conditional"], 0)} случаях. Меньше фактически выпущенных акций в {decimal(other["fewer_sent"], 0)} случаях по всем разошедшимся входам. При совпавших входах хотя бы один реализованный запас до прав сократился в {same["worse_before_rights_union"]} сравнениях, при разных входах в {decimal(other["worse_before_rights_union"], 0)}. Меньший запас может оставаться положительным. Столбцы относительного запаса используют NAV своей стадии. [Счетчики по парам и совпадению входа](budget_pairs.csv) [Сравнения на каждом шаге](budget_steps.csv.gz)
{example_text(budget, ledger)}
Учебные шаги описывают работу условий допуска на одной вымышленной ленте. Возможность двух фаз на бирже, исполнение на рынке и рыночный риск остаются UNKNOWN. Рыночный прогон имеет статус STOP
"""
