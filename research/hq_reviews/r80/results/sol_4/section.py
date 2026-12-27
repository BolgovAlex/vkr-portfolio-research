"""Фрагмент главы об условном лимите и величине ценового запаса"""

from decimal import Decimal, localcontext
from fractions import Fraction


SIDES = {"buy": "Покупка", "sell": "Продажа"}
COHORTS = {"active": "Активные", "former": "Ранее активные"}


def number(value, places=2):
    ratio = Fraction(value)
    with localcontext(prec=50):
        exact = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return f"{exact:,.{places}f}".replace(",", " ").replace(".", ",")


def pct_range(lower, upper):
    if lower is None or upper is None:
        return "-"
    if lower == upper:
        return f"{number(100 * lower)}%"
    return f"от {number(100 * lower)}% до {number(100 * upper)}%"


def base_table(moves, coverage):
    lookup = {(row["year"], row["cohort"], row["side"]): row for row in coverage if row["shift_bp"] == 0}
    lines = [
        "| Старт | Состав | Ключей с ценами / всего | Медиана движения, б.п. от сигнала | Исходные отказы покупки / продажи |",
        "|---|---|---:|---:|---:|",
    ]
    for row in moves:
        cohort, year = row["cohort"], row["year"]
        if cohort not in COHORTS:
            continue
        buy, sell = (lookup[year, cohort, side]["initial_refusal_known"] for side in ("buy", "sell"))
        lines.append(f"| {year} | {COHORTS[cohort]} | {row['known']} / {row['total']} | {number(row['move_median_bp'])} | {buy} / {sell} |")
    return "\n".join(lines)


def sensitivity_table(rows):
    lines = [
        "| Старт | Состав | Сторона | Ключей / пропусков | Новые отказы при 100 б.п. | Доля среди всех | Доля среди исходно допустимых |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for row in rows:
        if row["shift_bp"] != 100 or row["cohort"] not in COHORTS:
            continue
        all_rows = pct_range(row["fraction_among_all_lower"], row["fraction_among_all_upper"])
        admitted = pct_range(row["fraction_among_initial_pass_lower"], row["fraction_among_initial_pass_upper"])
        lines.append(f"| {row['year']} | {COHORTS[row['cohort']]} | {SIDES[row['side']]} | {row['total']} / {row['unknown']} | "
                     f"{row['new_refusal_known']} | {all_rows} | {admitted} |")
    return "\n".join(lines)


def extremes_table(extrema):
    lines = [
        "| Вариант Close, дата и выпуск | C, центы | Запас покупки / продажи, б.п. | Один цент, б.п. | Сдвиг после округления при 1 б.п., центы / б.п. |",
        "|---|---:|---:|---:|---:|",
    ]
    for kind, label in (("cheapest_close", "Минимум"), ("most_expensive_close", "Максимум")):
        buy, sell = (next(row for row in extrema if row["scope"] == "active" and row["case"] == kind and row["side"] == side)
                     for side in ("buy", "sell"))
        if (buy["date"], buy["security_id"]) == (sell["date"], sell["security_id"]):
            lines.append(f"| {label}, {buy['date']}, {buy['security_id']} | {buy['close_cents']} | "
                         f"{number(buy['signed_headroom_bp'])} / {number(sell['signed_headroom_bp'])} | "
                         f"{number(buy['one_cent_bp'], 4)} | {buy['actual_adverse_ticks_at_1_bp']} / "
                         f"{number(buy['effective_adverse_bp_at_1_bp'], 4)} |")
        else:
            for row in (buy, sell):
                reserves = number(row["signed_headroom_bp"])
                lines.append(f"| {label}, {SIDES[row['side']]}, {row['date']}, {row['security_id']} | {row['close_cents']} | "
                             f"{reserves} | {number(row['one_cent_bp'], 4)} | {row['actual_adverse_ticks_at_1_bp']} / "
                             f"{number(row['effective_adverse_bp_at_1_bp'], 4)} |")
    return "\n".join(lines)


def render(summary):
    moves, coverage = (summary[name] for name in ("movements", "coverage"))
    changes = {shift: sum(row["new_refusal_known"] for row in coverage if row["cohort"] == "all" and row["shift_bp"] == shift)
               for shift in (0, 1, 10, 100)}
    witness = next(row for row in summary["extrema"] if (row["scope"], row["case"], row["side"]) == ("active", "first_touch", "sell"))
    example = next(row for row in coverage if (row["year"], row["cohort"], row["side"], row["shift_bp"]) == ("2020", "active", "buy", 100))
    unknown_example = next(row for row in coverage if (row["year"], row["cohort"], row["side"], row["shift_bp"]) == ("2021", "former", "buy", 100))
    all_share = number(100 * example["fraction_among_all_lower"])
    admitted_share = number(100 * example["fraction_among_initial_pass_known"])
    return f"""# Границы условного исполнения на первом закрытии

На 36 первых закрытиях после сигналов трех стартов США 2019-2021 сопоставлены {summary['active_signal_keys']} активных и {summary['former_signal_keys']} ранее активных ключей. Для каждого старта выдержаны 252 перехода. Ключ включает год, сигнал, дату первого закрытия и выпуск. Отметка сигнала $P$ и цена первого закрытия $C$ берутся из разных наблюдений панели. У всех активных ключей обе цены условно известны. Еще {summary['unknown_price_pairs']} пар среди ранее активных остаются UNKNOWN. Цена для возможного выхода нужна даже по выпуску вне текущего состава

## Исходное движение и лимиты

Движение от сигнала равно $10\\,000(C/P-1)$ б.п. Для покупки целый лимит $L_b=\\lfloor21P/20\\rfloor$, для продажи $L_s=\\lceil19P/20\\rceil$. Покупка проходит при $C\\le L_b$, продажа при $C\\ge L_s$. Обе проверки включают равенство. Один ключ может быть допустим по обеим сторонам. В таблице речь об условной проверке цены, а числа по покупкам и продажам считаются раздельно

{base_table(moves, coverage)}

Ранее активный выпуск означает, что он уже встречался в составе этого старта и сейчас из него исключен. Такой статус сохраняет потребность проверки цены отдельно от доказательства остатка. [Построчная проверка 2019](first_session_2019.csv), [2020](first_session_2020.csv) и [2021](first_session_2021.csv)

## Сдвиг от первого закрытия и шаг цента

Пусть $t\\ge0$ задан в б.п. от $C$. Новая цена покупки равна $\\lceil C(1+t/10\\,000)\\rceil$, цена продажи $\\lfloor C(1-t/10\\,000)\\rfloor$. Требуется положительная цена. Так как лимиты целые, $\\lceil x\\rceil\\le L_b$ эквивалентно $x\\le L_b$, а $\\lfloor x\\rfloor\\ge L_s$ эквивалентно $x\\ge L_s$. Для исходно допустимой цены точное касание происходит при запасе $t_b^*=10\\,000(L_b-C)/C$ или $t_s^*=10\\,000(C-L_s)/C$. При равенстве сделка еще допустима по цене. Любое большее $t$ переводит ее за лимит. Первый целый сдвиг с отказом равен $\\lfloor t^*\\rfloor+1$ б.п. Один цент от базы $C$ соответствует $10\\,000/C$ б.п.

Для `{witness['security_id']}` на {witness['date']} исходная цена {witness['close_cents']} центов, нижний лимит {witness['limit_cents']} центов. Продажа проходит при сдвиге ровно {witness['touch_bp']} б.п. На следующем неблагоприятном тике {witness['next_adverse_tick_cents']} центов получается отказ. На шкале целых б.п. первый отказ появляется при {witness['first_integer_refusal_bp']} б.п. Дневное движение от сигнала и допустимый сдвиг от $C$ имеют разные знаменатели

На сетке 0, 1 и 10 б.п. среди известных ключей новых отказов не было. При 100 б.п. их {changes[100]}, все в 2020 году. Исходные отказы считаются отдельно. [Сдвиги 2019](sensitivity_2019.csv), [2020](sensitivity_2020.csv) и [2021](sensitivity_2021.csv)

## Доля чувствительных ключей

Событие чувствительности - переход из исходно допустимой цены в отказ при указанном неблагоприятном сдвиге. Основной знаменатель содержит все ключи группы на стороне, в том числе исходные отказы и пропуски. Второй знаменатель содержит только исходно допустимые ключи. Для известных цен доля вычисляется непосредственно. Для пропуска допустимы только положительные целые центы и сохраненная информация о другой цене, если она есть. Границы каждого столбца относятся к отдельной стороне и отдельному сдвигу

Обозначим через $N$ все ключи, через $A$ известные исходно допустимые, через $F$ известные новые отказы, через $U$ пропуски. В этой панели у {summary['unknown_price_pairs']} пропусков нет обеих цен, поэтому при положительном сдвиге любой из них может остаться допустимым, не пройти исходный лимит или стать новым отказом. На фиксированной базе пределы равны $F/N$ и $(F+U)/N$. Среди исходно допустимых наименьшая доля достигается, когда пропуски пополняют базу без новых отказов, а наибольшая когда они пополняют оба счетчика. Это дает $F/(A+U)$ и $(F+U)/(A+U)$ в наблюдаемых группах. При нулевом сдвиге новые отказы невозможны

{sensitivity_table(coverage)}

Например, в активном составе 2020 года при 100 б.п. у покупок {example['new_refusal_known']} переходов на знаменателе {example['total']}, или {all_share}%. Среди исходно допустимых знаменатель {example['initial_pass_known']} и доля {admitted_share}%. Для ранее активных выпусков 2021 года на каждой стороне условная доля на всех {unknown_example['total']} ключах может быть от нуля до {unknown_example['fraction_among_all_upper']} за счет пропусков. [Точные доли и достигающие счетчики на всей сетке](coverage.csv)

## Дешевая и дорогая бумага

Ниже взяты крайние $C$ среди исходно допустимых активных ключей. При равной цене выбран более ранний ключ, затем код выпуска. Для обеих сторон в этой группе крайние ключи совпали. В последнем столбце показан сдвиг после округления, когда в сценарии задан 1 б.п.

{extremes_table(summary['extrema'])}

На дешевой бумаге один цент дает больший относительный шаг, поэтому запрос 1 б.п. превращается примерно в 4,10 б.п. На дорогой бумаге движение на 25 центов лишь немного превышает 1 б.п. Это различие в дискретности цены поверх запаса до лимита. [Крайние ключи и первые касания](extrema.csv)

Результат относится к условным отметкам и проверке цены. Фактическое исполнение, спред, объем аукциона, глубина стакана и проскальзывание остаются UNKNOWN
"""
