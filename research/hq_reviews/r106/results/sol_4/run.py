"""Публичный повтор R106 Sol 4 по помесячным архивным агрегатам."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from report import history_parts, monthly_rows, priorities, windows, yearly

R106 = Path("research/hq_reviews/r106")
BASE = "5560732d81101d50be68f4248427688fbb1d0b02"


def csv_output(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def integer_text(value):
    return f"{value:,}".replace(",", " ")


def decimal_text(value, multiple=1):
    return f"{float(multiple * Fraction(value)):.2f}".replace(".", ",")


def pair_interval(lower, upper):
    return f"{integer_text(lower)}-{integer_text(upper)}" if lower != upper else integer_text(lower)


def render_section(summary, prioritised):
    scopes = summary["windows"]
    separate = {row["scope"]: row for row in summary["history_parts"]}
    short = separate["BASE_25_YEARS"]
    early = separate["FIRST_38_WITHOUT_H60"]
    compared = separate["COMPARABLE_H60"]
    highest = {
        (row["scope"], row["criterion"]): row for row in prioritised
        if row["priority"] == 1
    }
    one_priority = highest["BASE_25_YEARS", "one_gap"]
    incomplete_priority = highest["BASE_25_YEARS", "incomplete"]
    missing_priority = highest["BASE_25_YEARS", "gap_sessions"]
    mixed_priority = highest["BASE_25_YEARS", "full_multi_source"]
    early_priority = highest["FIRST_38_WITHOUT_H60", "gap_sessions"]
    cover_lines = []
    recovery_lines = []
    long = next(row for row in scopes if row["years"] == 50 and row["scope"] == "WHOLE_WINDOW")
    for row in scopes:
        scope = "все" if row["scope"] == "WHOLE_WINDOW" else "полная маска"
        cover_lines.append(
            f"| {row['years']} | {scope} | {row['months']} | {integer_text(row['p'])} | "
            f"{integer_text(row['x60'])} ({decimal_text(row['x60_share_p_exact'], 100)}%) | "
            f"{integer_text(row['single'])} ({decimal_text(row['single_share_x60_exact'], 100)}%) | "
            f"{integer_text(row['one_gap'])} | "
            f"{integer_text(row['many_gaps'])} | {decimal_text(row['mean_missing_per_incomplete_exact'])} | "
            f"{decimal_text(row['mean_tail_per_incomplete_exact'])} |"
        )
        recovery_lines.append(
            f"| {row['years']} | {scope} | {integer_text(row['recover_1'])} | "
            f"{pair_interval(row['recover_le2_lower'], row['recover_le2_upper'])} | "
            f"{pair_interval(row['recover_le5_lower'], row['recover_le5_upper'])} | "
            f"{row['min_x60']} → {row['min_x60_after_recover_1']} |"
        )
    cover_table = "\n".join(cover_lines)
    recovery_table = "\n".join(recovery_lines)
    return f"""# Неполные ценовые истории на четырех горизонтах

## Что остается после снятия условия членства

P означает наличие текущих пар отметок за 253 последовательные сессии. X60 дополнительно требует покрыть предыдущие окна и конечные отметки без требования прежнего членства. Поэтому единица наблюдения - пара сигнала и ряда внутри P. Один источник считается только среди полных X60. Полная календарная маска требует, чтобы все окно входило в область известных исключений с 1990 года

| Горизонт, лет | Срез | Месяцы | P | X60, доля P | Один источник, доля X60 | Один пропуск | Несколько | Среднее пропусков в неполном | Средняя непрерывная длина в неполном |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{cover_table}

Доля X60 равна сумме X60 по месяцам, деленной на сумму P. Среднее число пропущенных сессий равно сумме пропусков, деленной на число неполных пар. Длина непрерывного участка считается назад от сигнала до первого пропуска и ограничена началом окна. Ее среднее по всем P имеет знаменатель P. Для неполных пар из суммы длин непрерывных участков вычитается X60, умноженный на длину соответствующего месячного окна. Знаменатель после вычитания равен P минус X60

За 1997-2021 годы X60 составляет {decimal_text(short['x60_share_p_exact'], 100)}% от P, один код источника сохраняют {decimal_text(short['single_share_x60_exact'], 100)}% от X60. В неполной паре в среднем пропущено {decimal_text(short['mean_missing_per_incomplete_exact'])} сессии, непрерывно известно от конца окна {decimal_text(short['mean_tail_per_incomplete_exact'])}. Средняя длина такого участка среди всех P равна {decimal_text(short['mean_tail_per_p_exact'])} сессии

В 25-летнем окне из {integer_text(short['p_without_continuous'])} пар без непрерывного членства {integer_text(short['extra'])} проходят ценовое условие X60. Еще {integer_text(short['incomplete_without_continuous'])} остаются неполными, к ним добавляются {integer_text(short['incomplete_with_continuous'])} неполных среди непрерывно входивших. У {integer_text(short['extra_one_source'])} из добавленных один код источника. Во всем X60 требование одного кода сокращает покрытие на {integer_text(short['full_multi_source'])} пар. Единый код описывает технический признак ряда и не подтверждает личность выпуска

## Что дает поиск недостающих отметок

Рассматривается подтверждение обычной и скорректированной отметки по исходным правилам на каждой пропущенной сессии. Бюджет относится к числу пропусков в одной паре. По одной сессии условный прирост точно равен числу пар с ровно одним пропуском. Для бюджета два или пять показаны границы суммарного числа пар, включая ряды с одним пропуском. Расчет не требует подстановки цен

| Горизонт, лет | Срез | Ровно одна | Не больше двух | Не больше пяти | Минимальная ширина X60 после одной |
| ---: | --- | ---: | ---: | ---: | --- |
{recovery_table}

В окне 25 лет подтверждение одиночных пропусков добавило бы {short['recover_1']} пар, или {decimal_text(short['one_gap_share_incomplete_exact'], 100)}% от всех неполных. Минимум вырос бы с {short['min_x60']} до {short['min_x60_after_recover_1']} кандидатов, а дата минимума сместилась бы с {short['min_x60_signal']} на {short['min_x60_after_recover_1_signal']}. Верхняя граница при двух пропусках равна {integer_text(short['recover_le2_upper'])}, при пяти равна {integer_text(short['recover_le5_upper'])}. Разность верхних границ составляет {short['recover_le5_upper'] - short['recover_le2_upper']}. Дополнительный реализуемый эффект отдельно неизвестен. Для ровно двух в этом окне границы равны {pair_interval(short['recover_exact2_lower'], short['recover_exact2_upper'])}, для ровно пяти внешние границы равны {pair_interval(short['recover_exact5_outer_lower'], short['recover_exact5_outer_upper'])}. В 50-летнем окне минимум после одиночных пропусков остается нулевым. При бюджете до пяти внешняя граница месячного минимума составляет {pair_interval(long['min_x60_after_recover_le5_lower'], long['min_x60_after_recover_le5_upper'])} кандидата

Пусть D - число сессий в окне, g - число пропусков ряда, t - длина его непрерывного конца. Из известных последних 253 сессий следует g не выше D минус 253. Из минимума t по месяцу следует уточненная верхняя граница C = D минус минимальное t. Для неполных рядов сумма дефицитов концов равна P × D минус сумма t и обозначается T. Сумма всех g равна G. Один ряд достигает дефицита C, поэтому максимальное g не меньше max(1, C + G - T). Условие также достаточно для размещения дефицитов. Ряду с максимальным g назначается дефицит C, затем оставшаяся сумма распределяется до C без уменьшения g. Внутри ряда один пропуск ставится непосредственно перед непрерывным концом, а остальные g-1 размещаются раньше

Среди n рядов с несколькими пропусками пусть u рядов имеют больше k, где k равно двум, четырем или пяти. Сумма пропусков этих n рядов лежит между 2(n-u) + (k+1)u и k(n-u) + Cu. Для u больше нуля нижняя граница увеличивается, если требуемый максимум g выше k+1. При u равном нулю проверяется, помещается ли требуемый максимум в k и достаточна ли сумма для одного такого ряда. По этим неравенствам вычисляются целые границы u. При фиксированном u любая целая сумма в допустимом диапазоне получается распределением по отдельным рядам. Для ровно пяти внешние границы даны разностью границ для бюджетов пять и четыре

Помесячные границы учитывают известные суммы и непрерывные концы. Их суммирование по сроку дает внешнюю оценку для архива с перекрывающимися окнами. Одна отсутствующая котировка может участвовать в нескольких сигнальных парах. В этих агрегатах нет связей, по которым можно посчитать уникальные отметки или подтвердить достижимость всего условного прироста одновременно

## Где искать данные в первую очередь

В 25-летнем окне максимум неполных пар приходится на {incomplete_priority['signal']} и равен {incomplete_priority['incomplete']}. В этот день {one_priority['one_gap']} пар имеют ровно один пропуск. Наибольшая сумма пропущенных сессий равна {integer_text(missing_priority['gap_sessions'])} на {missing_priority['signal']}. На {mixed_priority['signal']} у {mixed_priority['full_multi_source']} полных X60 больше одного кода источника. Для локального восстановления кандидатов первым приоритетом служат месяцы с большим числом одиночных пропусков. Для общей полноты важнее документировать длинные пробелы, переходы источника и устойчивые ключи выпусков

Первые {early['months']} месяцев 50-летнего окна дают {integer_text(early['x60'])} X60 при {integer_text(early['p'])} P, то есть {decimal_text(early['x60_share_p_exact'], 100)}%. H60 и эффект снятия членства для этих дат UNKNOWN. На {early_priority['signal']} в раннем сегменте отсутствует {integer_text(early_priority['gap_sessions'])} сессий по всем P, а точное восстановление одиночных пропусков не меняет нулевой минимум ранних месяцев. У всех {integer_text(early['single'])} полных ранних пар один код источника. На остальных {compared['months']} датах прирост X60 к H60 равен {integer_text(compared['extra'])}. Полная календарная маска показана отдельно, ранняя нехватка входов от этого не исчезает

Результаты описывают ценовую полноту условной индексной реконструкции. Знаменатель широкого рынка и историческая идентичность выпусков остаются UNKNOWN. В R106 не установлено ни одного пройденного года широкого счета, рыночный расчет STOP
"""


def run(root, out):
    with (root / R106 / "shared/coverage.csv").open(encoding="utf-8", newline="") as stream:
        monthly = monthly_rows(csv.DictReader(stream))
    by_year = yearly(monthly)
    horizons = windows(monthly)
    parts = history_parts(monthly)
    prioritised = priorities(monthly)
    manifest = R106 / "sol_4.sha256"
    summary = {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "wide_market_run": "STOP", "wide_market_status": "UNKNOWN",
        "wide_market_account_years": 0, "rows_filled_in_archive": 0,
        "outer_across_overlapping_signals": True,
        "windows": horizons, "history_parts": parts,
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (
        ("gaps.csv", by_year), ("windows.csv", horizons), ("monthly_bounds.csv", monthly),
        ("history_parts.csv", parts), ("priority_months.csv", prioritised),
    ):
        csv_output(out, name, result)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, prioritised), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
