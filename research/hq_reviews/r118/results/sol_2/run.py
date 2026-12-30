"""Детерминированная сдача R118 Sol 2."""

import argparse
from collections import Counter
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import analyze


TASK = Path("research/hq_reviews/r118")
UNKNOWN = Path("research/hq_reviews/r117/results/sol_4/output/r70_unknown.csv")
BASE = "d8077784ba7c6fcd84a0175c562d8498d0bb674c"
FIELDS = {
    "book_days": "year date model signal has_fills composition_status composition_reason pre_count post_count position_count saved_usd main_usd main_known_usd main_unresolved_positions main_gap_usd cta_usd cta_known_usd cta_unresolved_positions cta_gap_usd",
    "r70_cases": "year date model issue phase r70_status r117_reason reason_date pre post r79_status r79_reason signal has_fills",
    "boundaries": "year date model issue pre post phase reason main_usd cta_usd",
    "valuation_limits": "year date model issue post scenario reason",
    "coverage": "year model scenario dates signals complete_signals compared_dates exact_dates comparable_prefix exact_prefix prefix_end first_limit first_limit_reason first_gap first_gap_usd max_gap max_abs_gap_usd full_exits entries held unresolved_price_unit_rows largest_unresolved_position unresolved_composition_dates",
    "price_rank": "year date issue_count rank free_prices identified identified_issues status",
    "price_witness": "year date model issue_a qty_a price_a_usd alt_a_usd issue_b qty_b price_b_usd alt_b_usd delta_stock_usd saved_usd",
}


def load_tables(repo):
    paths = {name: TASK / "shared" / f"{name}.csv" for name in ("books", "positions", "marks")}
    paths["unknown"] = UNKNOWN
    tables = {}
    for name, path in paths.items():
        with (repo / path).open(encoding="utf-8", newline="") as stream:
            tables[name] = list(csv.DictReader(stream))
    return tables


def exact_text(amount):
    cents = amount * 100
    if cents.denominator != 1:
        return str(amount)
    dollars, part = divmod(abs(cents.numerator), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}{dollars}.{part:02d}"


def csv_value(value):
    if value is None:
        return "UNKNOWN"
    return exact_text(value) if isinstance(value, Fraction) else value


def summarize(analysis, tables, manifest_sha):
    cases = analysis["r70_cases"]
    primary = [row for row in analysis["coverage"] if row["scenario"] == "main"]
    fitted = [row for row in analysis["price_rank"] if row["status"] == "OK" and row["issue_count"]]
    groups = {}
    for year in sorted({row["year"] for row in primary}):
        possible = [row for row in cases if row["year"] == year]
        coverage = [row for row in primary if row["year"] == year]
        matching = [row for row in fitted if row["year"] == year]
        groups[year] = dict(
            verified_composition_dates=sum(row["dates"] - row["unresolved_composition_dates"] for row in coverage),
            complete_signals=sum(row["complete_signals"] for row in coverage),
            common_exact_prefix=min(row["exact_prefix"] for row in coverage),
            r117_issue_dates=len({(row["issue"], row["date"]) for row in possible}),
            r79_book_cases=len(possible),
            r79_zero_both=sum(row["r79_status"] == "ZERO_EXPOSURE" for row in possible),
            r79_positive_pre=sum(row["pre"] is not None and row["pre"] > 0 for row in possible),
            r79_positive_post=sum(row["post"] is not None and row["post"] > 0 for row in possible),
            r79_unproved=sum(row["r79_status"] == "UNKNOWN" for row in possible),
            book_cases_on_fills=sum(row["has_fills"] == "1" for row in possible),
            positive_issue_dates=sum(row["issue_count"] for row in matching),
            positive_post_book_positions=sum(row["held"] + row["entries"] for row in coverage),
            min_free_prices=min((row["free_prices"] for row in matching), default="UNKNOWN"),
            max_free_prices=max((row["free_prices"] for row in matching), default="UNKNOWN"),
        )
    comparisons = {}
    for scenario in ("main", "cta"):
        rows = [row for row in analysis["coverage"] if row["scenario"] == scenario]
        comparisons[scenario] = dict(
            compared_dates=sum(row["compared_dates"] for row in rows),
            exact_dates=sum(row["exact_dates"] for row in rows),
            unresolved_price_unit_rows=sum(row["unresolved_price_unit_rows"] for row in rows),
        )

    restored = [row for row in analysis["boundaries"] if row["reason"] == "FRESH_SEGMENT"]
    return dict(
        base=BASE, input_manifest_sha256=manifest_sha,
        inputs=dict(position_rows=len(tables["positions"]), book_dates=len(tables["books"]),
                    r117_cases=len(tables["unknown"])),
        strict_r70=dict(status="UNKNOWN", by_reason=dict(Counter(row["reason"] for row in tables["unknown"]))),
        by_year=groups,
        valuation=comparisons,
        phase_boundaries=dict(entries=sum(row["entries"] for row in primary),
                              full_exits=sum(row["full_exits"] for row in primary),
                              fresh_book_positions=len(restored), fresh_issue_dates=len(analysis["start_keys"]),
                              fresh_dates=len({(row["year"], row["date"]) for row in restored})),
        price_identification=dict(fitted_active_dates=len(fitted),
                                  rank_three_dates=sum(row["rank"] == 3 for row in fitted),
                                  individually_identified_prices=sum(row["identified"] for row in fitted),
                                  free_prices_bounds=[min(row["free_prices"] for row in fitted),
                                                      max(row["free_prices"] for row in fitted)] if fitted else None),
        witness=analysis["price_witness"],
        restrictions=dict(strict_FE_calendar="STOP", historical_price_availability="UNKNOWN",
                          actual_r70_holdings_between_signals="UNKNOWN", delivery="UNKNOWN",
                          broad_market_25_years="UNKNOWN", market_run="STOP"),
    )


def section(s):
    years = s["by_year"]
    counts = s["inputs"]
    values = s["valuation"]
    phases = s["phase_boundaries"]
    identification = s["price_identification"]
    case_rows = []
    for year, row in years.items():
        case_rows.append(
            f'| {year} | {row["r117_issue_dates"]} | {row["r79_book_cases"]} | {row["r79_zero_both"]}'
            f' | {row["r79_positive_pre"]} / {row["r79_positive_post"]} | {row["r79_unproved"]} |'
        )
    example = ""
    if s["witness"]:
        w = s["witness"][0]
        a0, a1, b0, b1 = (exact_text(w[field]).replace(".", ",") for field in
                           ("price_a_usd", "alt_a_usd", "price_b_usd", "alt_b_usd"))
        da = exact_text(w["alt_a_usd"] - w["price_a_usd"]).replace(".", ",")
        db = exact_text(w["alt_b_usd"] - w["price_b_usd"]).replace(".", ",")
        example = (
            f'На закрытии {w["date"]} каждая из книг H, B и M держала {w["qty_a"]} акций выпуска {w["issue_a"]} '
            f'и {w["qty_b"]} акций выпуска {w["issue_b"]}. Если повысить первую цену с {a0} до {a1} USD '
            f'и снизить вторую с {b0} до {b1} USD, разность стоимости каждой книги составит '
            f'{w["qty_a"]} x {da} + {w["qty_b"]} x ({db}) = 0 USD. Остальные котировки фиксированы. '
            'Обе цены остаются положительными и лежат на сетке в один цент\n\n'
        )
    free = identification["free_prices_bounds"]
    freedom = f'Число свободных координат лежит от {free[0]} до {free[1]}' if free else "Размер неустановленной части остается UNKNOWN"
    prefixes = ", ".join(f'{year} - {row["common_exact_prefix"]}' for year, row in years.items())
    zero_links = sum(row["r79_zero_both"] for row in years.values())
    book_links = sum(row["r79_book_cases"] for row in years.values())
    return f"""# Неизвестный состав и проверка стоимости сохраненных акций

В R117 для {counts["r117_cases"]} пар выпуска и даты потребность книги в оценке оставалась UNKNOWN. На этих датах между сигналами R70 состав из исходной описи не установлен. Во второй версии используется уже опубликованный условный регистр R79 со стартом с нуля и изменениями количества только по 1 387 сохраненным исполнениям. Сверены входящие количества с предыдущим закрытием и число открытых позиций на {sum(row["verified_composition_dates"] for row in years.values())} датах книг, включая {sum(row["complete_signals"] for row in years.values())} сигналов. Сверка поименного состава на сигналах относится к подготовке штаба. [Описание подготовки R118](../../../README.md#сохраненные-позиции)

| Год | Пар выпуска и даты R117 | Проверок по книгам | Ноль до и после | Положительных до / после | Условных UNKNOWN |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(case_rows)}

Условный ноль до и после торгов подтвержден в {zero_links} из {book_links} проверок по книгам. Дополнительная отметка для этих нулевых остатков не меняет стоимость акций. Строгий результат R117 по всем {counts["r117_cases"]} случаям сохраняет UNKNOWN

Сумма произведений положительных остатков после операций на цены S04 совпала с записанной стоимостью акций в {values["main"]["exact_dates"]} из {counts["book_dates"]} оценок по main и в {values["cta"]["exact_dates"]} из {counts["book_dates"]} по cta_first. Проверены {sum(row["positive_post_book_positions"] for row in years.values())} обращений к отметкам по {sum(row["positive_issue_dates"] for row in years.values())} ключам года, даты и выпуска. Длина общего начального участка по основному варианту, включая нулевое состояние, составила в датах {prefixes}. Среди {phases["entries"]} входов с нуля на начальную дату участка S04 пришлись {phases["fresh_book_positions"]} обращений по {phases["fresh_issue_dates"]} парам выпуска и даты. После {phases["full_exits"]} полных выходов остаток выпуска в книге равен нулю

Совпадение итогов не определяет индивидуальные цены. Для одной даты обозначим через Q матрицу количеств с тремя строками для книг и столбцами для выпусков. Уравнение Q p = b связывает общий вектор цен с тремя итогами стоимости акций. Цена выпуска определяется из этих уравнений, если удаление его столбца уменьшает ранг. Иначе столбец выражается через остальные и существует ненулевое изменение этой цены вместе с другими, сохраняющее все три итога. При положительной исходной цене достаточно малого изменения, чтобы цены остались положительными

Из {identification["fitted_active_dates"]} покрытых датированных срезов с положительными остатками у {identification["rank_three_dates"]} ранг равен трем. При непрерывных положительных ценах число однозначно определяемых индивидуальных цен по итогам трех книг равно {identification["individually_identified_prices"]}. {freedom}

{example}Вывод относится к установленным остаткам R79 и условию общей номинальной единицы. Фактический состав R70 между сигналами, историческая доступность версии S04, поставка акций и пригодность входов для 25 лет широкого рынка остаются UNKNOWN. Прежняя строгая остановка FE по календарю выплаты сохраняет статус STOP
"""


def write_result(repo, output):
    tables = load_tables(repo)
    analysis = analyze(tables)
    manifest = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    result = summarize(analysis, tables, manifest)
    output.mkdir(parents=True, exist_ok=True)
    for name, columns in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: csv_value(value) for key, value in row.items()} for row in analysis[name])
    (output / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True,
                                                    default=exact_text) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(result), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
