"""Фрагмент рукописи по результатам разложения"""

from fractions import Fraction


NAMES = {
    "net_move": "Чистое движение", "mandatory_add": "Надбавка к минимуму из-за обязательных продаж",
    "exchange": "Остальной обмен", "gross": "Полный оборот",
}


def number(value, digits=2, signed=False):
    sign = "+" if signed else ""
    return format(Fraction(value), f"{sign}_.{digits}f").replace("_", " ").replace(".", ",")


def usd(value, digits=2):
    return number(Fraction(value, 1_000_000), digits)


def table(header, rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in [header, ["---"] * len(header), *rows])


def section(receipt, tables):
    title = "# Необходимый оборот и запас для его снижения в портфелях США"
    if receipt["status"] != "OK":
        issue = receipt["issues"][0]
        return f'{title}\n\n{receipt["status"]} по ключу {issue["key"]}. {issue["reason"]}\n'

    annual_table = table(
        ["Книга", "Чистое движение, %", "Надбавка, %", "Остальной обмен, %", "Минимум, %", "Полный оборот, %"],
        [[row["model"], *(number(100 * row[f"{name}_ratio"])
                         for name in ("net_move", "mandatory_add", "exchange", "minimum", "gross"))]
         for row in tables["annual"]]
    )
    calendar = tables["calendar"]
    last_month = calendar[-1]["month"]
    paired = [row for row in calendar if row["month"] == last_month]
    pair_table = table(
        ["Пара", "Чистое движение, п.п.", "Надбавка, п.п.", "Остальной обмен, п.п.", "Всего, п.п."],
        [[row["pair"], *(number(row[f"{name}_ytd_pp"], signed=True) for name in NAMES)] for row in paired]
    )
    highlights = [row for row in tables["largest"] if row["pair"] == "B-M"]

    def dates_for(part, sign):
        return ", ".join(f'{row["execution"]} ({number(row["gap_pp"], signed=True)})'
                         for row in highlights if (row["part"], row["sign"]) == (part, sign)) or "Нет"

    rank_table = table(
        ["Часть разрыва B-M", "Крупнейшие положительные вклады, п.п.", "Крупнейшие отрицательные вклады, п.п."],
        [[name, dates_for(part, "POSITIVE"), dates_for(part, "NEGATIVE")] for part, name in NAMES.items()]
    )
    example = next(r for r in tables["rotation"] if (r["model"], r["execution"]) == ("B", "2020-07-01"))
    missed = next(r for r in tables["rotation"] if (r["model"], r["execution"]) == ("H", "2020-03-02"))
    b, h = tables["limits"]
    lead = paired[0]
    cut_table = table(
        ["Дата", "Доступно к снятию, п.п.", "Снято в свидетеле, п.п.", "Снятый номинал, USD"],
        [[row["execution"], number(100 * row["exchange_capacity_ratio"]), number(100 * row["witness_removed_ratio"]),
          usd(row["witness_removed_micro"])]
         for row in tables["witness"] if row["model"] == "B" and row["witness_removed_ratio"] > 0]
    )
    return f"""{title}

На условном пути разработки с 2019-12-31 по {receipt['last_common']} оборот Келли с бустингом (B) превысил оборот календарного Марковица (M) на {number(lead['gross_ytd_pp'])} п.п. Главный вклад дала часть оборота сверх чистого вложения и обязательного минимума, {number(lead['exchange_ytd_pp'], signed=True)} п.п. Надбавка за обязательные продажи уменьшила разрыв на {number(-lead['mandatory_add_ytd_pp'])} п.п. Чтобы уложиться в допуск S01 при неизменных капиталах, чистых вложениях и объемах обязательных продаж, B нужно снять {number(100 * b['exchange_fraction_to_remove'])}% избыточной части нормированного оборота. В непрерывной модели для этого требуется изменить минимум {b['minimum_changed_batches']} партий

## Разложение одной партии

Пусть $P$ - номинал исполненных покупок, $S$ - номинал исполненных продаж, $F$ - часть $S$, отмеченная как обязательный выход, $G=P-S$. Все суммы в USD до комиссии. При заданных $G$ и $F$ доступны агрегаты с $P=S+G\\geq0$ и $S\\geq F$. Минимальный оборот $T_* = G+2S_*$ достигается при $S_* = \\max(F,-G)$ и $P_* = G+S_*$

Без обязательных продаж нижняя граница равна $|G|$. Надбавка к ней составляет $T_*-|G|=2(F-\\max(0,-G))_+$. Остальной обмен составляет $P+S-T_*=2\\min(P,S-F)$. Снижение оборота на произвольную величину от нуля до этого остатка достижимо в суммах партии равным уменьшением покупок и необязательных продаж. Так сохраняются чистое вложение и сумма обязательных продаж

У B {example['execution']} покупки составили {usd(example['purchases_micro'])} USD, продажи {usd(example['sales_micro'])} USD, в том числе {usd(example['mandatory_sales_micro'])} USD обязательных. Чистое вложение равно {usd(example['net_micro'])} USD, надбавка {usd(example['mandatory_add_micro'])} USD, остальной обмен {usd(example['exchange_micro'])} USD. Их сумма {usd(example['gross_micro'])} USD совпадает с оборотом партии, или {number(100 * example['gross_ratio'])}% от {usd(example['nav_before_micro'], 6)} USD капитала перед исполнением

У H {missed['execution']} исполнено {missed['filled_orders']} подач. Из них обязательных продаж - {missed['mandatory_filled_orders']}. Отказов было {missed['refused_orders']}, входящих позиций без подачи - {missed['unsubmitted_held_positions']}. Отказ дает нулевой исполненный номинал. Обязательность выхода берется из сохраненного признака поданной заявки. В первом пакете {receipt['first_execution']} покупки финансировались с начального счета и весь оборот соответствует чистому движению

## Масштаб годового разрыва

Для каждой из {receipt['batch_count']} партий делим каждую часть на капитал $V_i^-$ непосредственно перед ее исполнением и складываем отношения за год. Все {receipt['two_way_nav_checks']} знаменателей сошлись двумя способами. Первый берет NAV закрытия плюс комиссию партии. Второй складывает входящие акции по ценам исполнения, входящие деньги, выручку к расчету, права и новые начисления. Суммы в USD и точные отношения по каждой партии приведены в rotation.csv

{annual_table}

{pair_table}

{rank_table}

В таблице указано до трех вкладов каждого знака. В calendar.csv приведены суммы по каждому календарному месяцу и накопленные значения к его последнему закрытию. Округление таблиц применяется к каждому числу отдельно

## Сколько партий должно измениться в непрерывной модели

При фиксированном M предельный оборот кандидата равен {number(100 * b['target_ratio'])}%. Нижняя граница B равна {number(100 * b['floor_ratio'])}%, запас от нее до порога {number(100 * b['floor_headroom_ratio'])} п.п. Для достижения порога требуется снять {number(100 * b['required_reduction_ratio'])} п.п. из {number(100 * b['exchange_ratio'])} п.п. остального обмена. У H нижняя граница {number(100 * h['floor_ratio'])}%, исходный оборот {number(100 * h['actual_ratio'])}%, запас по исходному обороту {number(100 * h['actual_headroom_ratio'])} п.п. H уже укладывается в допуск и может сохранить все 12 партий

Упорядочим партии по величине снимаемого обмена в долях $V_i^-$. Для любого набора из $k$ партий его емкость не превосходит суммы $k$ наибольших остатков. Поэтому у B четырех партий недостаточно, даже если убрать все {number(100 * b['capacity_before_minimum_ratio'])} п.п. обмена в четырех крупнейших. Сумма пяти крупнейших составляет {number(100 * b['capacity_at_minimum_ratio'])} п.п. В первых четырех берем весь остаток и в пятой только часть до точного равенства порогу

{cut_table}

Свидетель фиксирует денежные суммы по партиям и сохраняет исходные $G$, $F$ и знаменатели. Равенство оборота порогу выполнено на точных дробях, в таблице суммы округлены. Для H свидетель с нулем изменений - сохраненные суммы всех партий

## Границы вывода

Расчет относится к одной условной траектории PLAN_CLOSE_3 со ставкой 3 б.п. на сторону. Условия на отдельные бумаги, целые лоты, кассу, резервы, задачу выбора портфеля и исполнение при другой подаче определяют торговую выполнимость отдельно. Она остается UNKNOWN, как и новый путь при основной ставке S01 10 б.п. на сторону. Строгий рыночный переход остается STOP. Рыночные результаты E и C UNKNOWN при допуске NOT_GRANTED
"""
