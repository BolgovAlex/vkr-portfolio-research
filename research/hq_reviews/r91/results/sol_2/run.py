"""Публикация данных экрана и пояснения к просадке R91"""

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from drawdown import Point, merge, summarize
from study import BASE, DAILY_COLUMNS, MODELS, SCREEN_COLUMNS, VARIANTS, YEARS, Refusal, calculate


AUTHOR_TESTS = 15
TABLES = {
    "screen": SCREEN_COLUMNS, "daily": DAILY_COLUMNS, "capital": (), "extrema": (),
    "boundary": (), "joins": (),
}


def exact_decimal(value):
    with localcontext() as context:
        context.prec = 1 + len(str(abs(value.numerator))) + 4 * len(str(value.denominator))
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    if Fraction(decimal) != value:
        raise ValueError("Для суммы в USD требуется конечная десятичная запись")
    return format(decimal, "f")


def public_value(field, value):
    if isinstance(value, Fraction):
        return exact_decimal(value) if field.endswith("_usd") else format(value, ".12f")
    if isinstance(value, date):
        return value.isoformat()
    return value


def public_row(row):
    return {field: public_value(field, value) for field, value in row.items()}


def write_csv(path, rows, columns):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(public_row, rows))


def refusal_probes():
    a, b, c = (Point(date(2000, 1, index), Fraction(nav)) for index, nav in enumerate((100, 90, 85), 1))
    first = summarize([a, b])
    result = []
    for case, other in (("SEAM_DATE", [c]), ("SEAM_NAV", [Point(b.day, Fraction(91)), c])):
        try:
            merge(first, summarize(other))
        except ValueError as error:
            result.append(dict(case=case, status="STOP", reason=str(error)))
        else:
            raise AssertionError(f"Модуль пропустил конфликт {case}")
    return result


def summarize_output(data):
    main_rows = [row for row in data["joins"] if row["method"] == "LEFT"]
    recovery_counts = {name: dict(sorted(Counter(
        row["recovery_status"] for row in data["extrema"]
        if row["window"] == name or name == "LOCAL" and row["window"].isdecimal()
    ).items())) for name in ("YEAR", "CORE", "LOCAL")}
    dates = {(row["year"], row["model"], row["window"]): row for row in data["screen"]}
    recovery_additions = []
    for year in YEARS:
        for model in MODELS:
            inside, whole = (dates[year, model, name] for name in ("CORE", "YEAR"))
            same_episode = all(inside[field] == whole[field] for field in ("peak_date", "trough_date"))
            if same_episode and inside["recovery_date"] is None and whole["recovery_date"] is not None:
                recovery_additions.append(dict(year=year, model=model, recovery_date=whole["recovery_date"]))
    return dict(
        source_sha=BASE,
        input_sha256=data["hashes"],
        status="OK",
        author_tests=AUTHOR_TESTS,
        screen_rows=len(data["screen"]),
        daily_rows=len(data["daily"]),
        merged_checks=len(data["joins"]),
        boundary_effects=list(map(public_row, data["boundary"])),
        year_order_changes=sum(any(row["year"] == year and row["core_rank"] != row["year_rank"]
                                   for row in data["boundary"]) for year in YEARS),
        naive_underestimates={name: sum(row["window"] == name and row["underestimate_pp"] > 0
                                         for row in main_rows) for name in ("YEAR", "CORE")},
        worst_underestimate={name: public_row(max((row for row in main_rows if row["window"] == name),
                                                  key=lambda row: row["underestimate_pp"]))
                              for name in ("YEAR", "CORE")},
        recovery_counts=recovery_counts,
        additional_year_recoveries=list(map(public_row, recovery_additions)),
        recovery_unknown_reason="NOT_OBSERVED_WITHIN_WINDOW",
        probes=refusal_probes(),
    )


def human(value, digits=6):
    return format(value, f".{digits}f").replace(".", ",")


def date_span(row):
    return f"{row['start']} - {row['end']}"


def ranking(group, field):
    return " < ".join(" = ".join(row["model"] for row in group if row[field] == rank)
                      for rank in sorted({row[field] for row in group}))


def chapter(data, result):
    index = {(row["year"], row["model"], row["window"]): row for row in data["extrema"]}
    target = max((row for row in data["joins"] if row["window"] == "YEAR"),
                 key=lambda row: row["underestimate_pp"])
    whole = index[target["year"], target["model"], "YEAR"]
    deepest_part = max((index[target["year"], target["model"], str(number)] for number in range(13)),
                       key=lambda row: row["max_drawdown_pct"])
    opening_losses = [row["max_drawdown_pct"] for row in data["screen"] if row["window"] == "0"]
    tail_losses = [row["max_drawdown_pct"] for row in data["screen"] if row["window"] == "12"]
    first = index["2019", "H", "YEAR"]
    first_core = index["2019", "H", "CORE"]
    text = [
        "## Что границы года меняют в измерении просадки",
        "",
        "На трех отдельных стартах США 2019, 2020 и 2021 годов сравниваются дневные оценки "
        "капитала H, B и M прежней условной версии R70. Год начинается с 100 000 USD. "
        "Внутреннее окно идет от закрытия после первого пакета до закрытия после последнего. "
        "Обе граничные оценки входят в окно. Для графика изменение в процентах считается от NAV "
        "собственного счета на старте соответствующего окна. [Капитал для графика](capital.csv)",
        "",
        "На дату t текущая просадка равна 100 × (1 - NAV(t) / P(t)), где P(t) - наибольшая оценка "
        "капитала от начала окна до t включительно. Максимальная просадка - наибольшее из этих "
        "значений. При равной глубине сохраняется первое дно, при равном пике - его последнее "
        "закрытие перед дном. [Окна и экстремумы](extrema.csv)",
        "",
        "| Старт | Весь год | Внутреннее окно | H, % | B, % | M, % | Порядок от меньшей просадки |",
        "| --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for year in YEARS:
        group = [row for row in data["boundary"] if row["year"] == year]
        depths = [human(row["year_drawdown_pct"]) if row["year_drawdown_pct"] == row["core_drawdown_pct"]
                  else f"{human(row['year_drawdown_pct'])} / {human(row['core_drawdown_pct'])}" for row in group]
        order = ranking(group, "year_rank")
        if order != ranking(group, "core_rank"):
            order += " / " + ranking(group, "core_rank")
        text.append(f"| {year} | {date_span(index[year, 'H', 'YEAR'])} | "
                    f"{date_span(index[year, 'H', 'CORE'])} | " + " | ".join(depths) + f" | {order} |")
    all_equal = all(len({row[f"{name.lower()}_drawdown_pct"] for name in VARIANTS}) == 1
                    for row in data["boundary"])
    text.extend([
        "",
        (
            "У каждой из девяти книг глубина максимальной просадки одинакова в четырех окнах. "
            "Добавление первого и последнего отрезков по одному или вместе сохраняет порядок книг"
            if all_equal else
            "В таблице через косую черту указаны значения всего года и внутреннего окна. "
            "Влияние каждой границы показано отдельно"
        ) + ". Локальная просадка первого отрезка составляет "
        f"{human(min(opening_losses))}-{human(max(opening_losses))}%, последнего "
        f"{human(min(tail_losses))}-{human(max(tail_losses))}%. "
        "[Добавление границ](boundary.csv)",
        "",
        f"Число наблюдаемых восстановлений меняется с {result['recovery_counts']['CORE'].get('OK', 0)} "
        f"до {result['recovery_counts']['YEAR'].get('OK', 0)} из девяти книг. "
        f"Для H в 2019 году пик от {first['peak_date']} достигнут снова {first['recovery_date']}, "
        f"после конца внутреннего окна {first_core['end']}. В этот год прирост H от начальных 100 000 USD "
        f"составил {human(first['growth_pct'])}%, внутри окна от "
        f"{human(first_core['start_usd'])} USD - {human(first_core['growth_pct'])}%. "
        "За пределы сохраненных закрытий поиск восстановления не продолжается",
        "",
        "### Соединение отрезков без потери пика",
        "",
        "Для соседних частей худший спад либо целиком находится в одной части, либо идет от "
        "пика левой части к минимуму правой. Для третьего случая глубина в долях единицы равна "
        "1 - минимум справа / максимум слева, если разность положительна. Уменьшение значения "
        "дна и увеличение значения пика углубляют спад, поэтому достаточно этих двух экстремумов. "
        "Для дат берем последнее достижение максимума слева и первое достижение минимума справа. "
        "Затем сравниваем все три эпизода по единым правилам равенства. Совпадающее закрытие "
        "на стыке имеет один NAV. Сводка сохраняет крайние оценки, оба экстремума и худший эпизод. "
        "Ее можно соединять слева направо, справа налево или попарным делением при той же хронологии. "
        f"Во всех {result['merged_checks']} сравнениях сводки полностью совпали с прямым дневным расчетом. "
        "Восстановление определяется по дневному ряду как первое закрытие после дна с NAV не ниже пика",
        "",
        f"У {whole['model']} в {whole['year']} году максимум локальных просадок равен "
        f"{human(deepest_part['max_drawdown_pct'])}% на отрезке {date_span(deepest_part)}. "
        f"База этой оценки - местный пик {deepest_part['peak_date']}. Для того же дна "
        f"{whole['trough_date']} с NAV {human(whole['trough_usd'])} USD надо учесть пик "
        f"{whole['peak_date']} с NAV {human(whole['peak_usd'])} USD. Глубина становится "
        f"{human(whole['max_drawdown_pct'])}%, разница равна "
        f"{human(target['underestimate_pp'])} п.п. Восстановление видно {whole['recovery_date']}. "
        "[Три группировки](joins.csv)",
        "",
        f"Максимум из отдельных частей занижает годовую просадку у "
        f"{result['naive_underestimates']['YEAR']} из девяти книг. "
        "Результат относится к сохраненным дневным оценкам данных разработки этой версии. "
        "Внутридневные минимумы и восстановление за пределами наблюдаемого окна остаются неизвестны. "
        "[Границы и допущения](../../../PLAN.md), [архив дневного NAV](../../../../r70/archive/daily.csv)",
        "",
    ])
    return "\n".join(text)


def run(root, out):
    data = calculate(root)
    result = summarize_output(data)
    out.mkdir()
    for name, columns in TABLES.items():
        write_csv(out / f"{name}.csv", data[name], columns)
    (out / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(chapter(data, result), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        run(args.root.resolve(), args.out.resolve())
    except Refusal as error:
        print(json.dumps(dict(status=error.status, key=error.key, reason=str(error)), ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
