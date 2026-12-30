"""Публикация проверки необходимости ценовых свидетельств R117."""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import LINK_FIELDS, QUEUE_FIELDS, UNKNOWN, analyze

CYCLE = Path("research/hq_reviews/r117")
BASE = "e85363a606d573c6b65d4d3251a2648af7edb4e8"
TABLES = (
    "obstacle_causes", "pareto", "phase_coverage", "version_year_needs",
    "native_price_checks", "signal_support", "r70_unknown", "queue", "queue_links", "pending_links",
)
EMPTY_FIELDS = {
    "queue": QUEUE_FIELDS,
    "queue_links": LINK_FIELDS,
    "pending_links": ("issue", "date", "version", "year", "book", "phase", "requirement", "reason"),
}


def _n(value):
    return format(value, ",").replace(",", " ")


def _scope_unknown(rows):
    years = defaultdict(Counter)
    for row in rows:
        for year in {ref.split("/")[0] for ref in row["possible_books"].split("|")}:
            years[year]["pairs"] += 1
            years[year]["need_both_if_held"] += bool(
                row["price_needed_if_exposed"] and row["unit_needed_if_exposed"]
            )
    return {year: dict(counts) for year, counts in sorted(years.items())}


def summarize(root, result):
    pareto = result["pareto"]
    top = [row for row in pareto if row["top_15"]]
    unknown = result["r70_unknown"]
    support = result["signal_support"]
    compatible = [row for row in support if row["conclusion"] == "COMPATIBLE_SIGNAL_ONLY"]
    priced_pairs = sum(row["priced_unit_unknown_pairs"] for row in pareto)
    top_priced_pairs = sum(row["priced_unit_unknown_pairs"] for row in top)
    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "lookup_pairs": result["lookup_size"],
        "confirmed_phase_union_pairs": result["observed_union"],
        "lookup_only_pairs": result["lookup_only_pairs"],
        "lookup_only_zero_prior_origins": result["lookup_only_zero_prior_origins"],
        "price_or_unit_obstacle_pairs": result["obstacle_pairs"],
        "observed_price_or_unit_obstacles": result["overlap_observed_pairs"],
        "observed_right_corrections": result["recorded_right_corrections_observed"],
        "two_fields_required_if_exposed_pairs": result["global_dual"],
        "confirmed_two_document_pairs": result["dual_observed"],
        "r70_positive_count_without_position_composition": {
            "obstacle_pairs": len(unknown),
            "book_date_pair_links": sum(row["possible_book_count"] for row in unknown),
            "price_and_unit_if_held": sum(
                bool(row["price_needed_if_exposed"] and row["unit_needed_if_exposed"]) for row in unknown
            ),
            "by_archive_start_year": _scope_unknown(unknown),
            "requirement": UNKNOWN,
        },
        "pareto": {
            "roots": len(pareto), "priced_unit_unknown_pairs": priced_pairs,
            "direct_priced_pairs": sum(row["direct_priced_pairs"] for row in pareto),
            "top_groups": len(top), "top_priced_pairs": top_priced_pairs,
            "top_share_exact": str(Fraction(top_priced_pairs, priced_pairs)),
            "top_direct_pairs": sum(row["direct_priced_pairs"] for row in top),
            "top_direct_root_dates": sum(bool(row["root_direct_book_phase_links"]) for row in top),
            "top_r70_unknown_pairs": sum(row["r70_priced_position_unknown_pairs"] for row in top),
        },
        "version_year_needs": result["version_year_needs"],
        "native_price_checks": result["native_price_checks"],
        "r68_link_checks": result["r68_link_checks"],
        "r70_link_checks": result["r70_link_checks"],
        "signal_support": {
            "outside_issue_date_pairs": len({(row["issue"], row["signal"]) for row in support}),
            "compatible_issue_date_pairs": len({(row["issue"], row["signal"]) for row in compatible}),
            "orders_checked": len(support),
            "matches_by_version": dict(Counter(row["version"] for row in compatible)),
            "execution_application": "STOP",
        },
        "queue": result["queue"],
        "earliest_case_fields": result["earliest"],
        "pending_unverified_phase_links": len(result["pending_links"]),
        "wind_requests": 0,
        "r70_interim_holdings_and_entitlements": UNKNOWN,
        "forecast_and_selection_effect": UNKNOWN,
        "historical_auction_execution_and_version_availability": UNKNOWN,
        "wide_market_run": "STOP",
    }


def section(data, result):
    pareto = data["pareto"]
    uncertain = data["r70_positive_count_without_position_composition"]
    r68 = data["r68_link_checks"]
    r70 = data["r70_link_checks"]
    native = {
        (row["version"], row["phase"]): row for row in data["native_price_checks"]
        if row["version"] == "R68"
    }
    support = data["signal_support"]
    mark_example = next(row for row in result["signal_support"] if row["issue"] == 258)
    mark = mark_example["mark_cents"]
    limit = mark_example["limit_cents"]
    share = Fraction(pareto["top_share_exact"])
    pct = format(100 * Decimal(share.numerator) / Decimal(share.denominator), ".2f").replace(".", ",")

    lines = [
        "# Какие ценовые пробелы затрагивают сохраненные книги США",
        "",
        f"Из {_n(data['price_or_unit_obstacle_pairs'])} препятствий S04 ни одно не встретилось в "
        f"{_n(data['confirmed_phase_union_pairs'])} парах выпуска и даты с подтвержденной фазой R68 или R70. "
        f"Контрольный поиск штаба охватывает {_n(data['lookup_pairs'])} пар. "
        f"Разность в {data['lookup_only_zero_prior_origins']} пару объясняют записи R68 с нулевым остатком до начисления. "
        "Объединение пар служит технической сверкой, "
        "сравнение книг сохраняет отдельные знаменатели",
        "",
        "| Версия | Год старта | Выпуск и дата | Потребности по полям | Привязки книги и фазы |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in data["version_year_needs"]:
        values = (
            row["version"], row["year"], _n(row["issue_date_pairs"]),
            _n(row["distinct_field_needs"]), _n(row["book_phase_links"]),
        )
        lines.append("| " + " | ".join(map(str, values)) + " |")
    lines.extend([
        "",
        f"Среди {pareto['roots']} первых разрывов единицы первые {pareto['top_groups']} групп по убыванию "
        f"числа пар с ценой дают {pareto['top_priced_pairs']} из {pareto['priced_unit_unknown_pairs']} таких пар "
        f"({pct}%). При равенстве счетчиков сортировка идет по дате первой причины и номеру выпуска. "
        f"Прямых касаний среди всех этих пар {pareto['direct_priced_pairs']}, среди первых 15 групп "
        f"{pareto['top_direct_pairs']}. У первых 15 групп ни одна пара выпуска и даты первого разрыва "
        "не затронула подтвержденную фазу",
        "",
        f"Для {uncertain['obstacle_pairs']} пар в R70 на нужную дату известен положительный счетчик позиций, "
        f"а состав выпуска вне подтвержденного сигнала UNKNOWN. В первых 15 группах есть "
        f"{pareto['top_r70_unknown_pairs']} таких пар с известной ценой и неизвестной единицей. "
        f"У {uncertain['price_and_unit_if_held']} из {uncertain['obstacle_pairs']} датированных пар при доказанной "
        "позиции потребовались бы одновременно первичное закрытие и документ о преобразовании количества. "
        f"На всей входной подборке препятствий таких пар {data['two_fields_required_if_exposed_pairs']}, "
        f"на подтвержденных фазах {data['confirmed_two_document_pairs']}. Индивидуальные права R70 остаются UNKNOWN",
        "",
        "## Что уже подтверждают сохраненные цены",
        "",
        f"С S04 совпали цены закрытия для {_n(native['R68', 'POSITION_CLOSE']['NUMERIC_AGREEMENT'])} "
        f"строк R68 с положительным остатком и цены проверки {native['R68', 'ORDER_CHECK']['NUMERIC_AGREEMENT']} "
        "заявки на следующей сессии. "
        "Для этих фаз в книге уже есть своя цена, новых применимых оценок и конфликтов при сравнении с S04 нет. "
        f"Подтверждены {r68['verified_fills']} строк исполнений R68 и "
        f"{_n(r70['verified_fills'])} привязок исполнений R70 к следующей сессии своей книги с тем же количеством "
        "со знаком и соблюденным лимитом. У R70 состав совпал со счетчиком на всех "
        f"{r70['signals_verified']} сигналах. Для {r70['orders_without_fill']} подач R70 отсутствует связанная "
        "строка исполнения, причины UNKNOWN. При прямом ценовом конфликте проверка первичного закрытия "
        "нужна для выбора единой цены той же даты и единицы. В наблюдаемых фазах такого конфликта не найдено",
        "",
        "## Сигнальные опоры и очередь",
        "",
        f"Вне дневного пути S04 есть {support['outside_issue_date_pairs']} пар, все они относятся к сигналам "
        f"сохраненных подач. На каждой паре отдельная условная опора совместима с лимитом при округлении. "
        f"Совпали {support['matches_by_version']['R68']} строки R68 и {support['matches_by_version']['R70']} "
        "строк R70. Например, у выпуска 258 на 30.09.2020 "
        f"{_n(mark)} центов дают лимит покупки {_n(limit)} цента по целой части 105P/100. "
        "Следующая сессия проверена по своему дневному ключу. Историческая доступность версии и цена сделки "
        "остаются UNKNOWN, использование сигнальной опоры на исполнении STOP",
        "",
        f"Запросов с подтвержденной зависимостью {len(data['queue'])}. "
        "Подтвержденного раннего случая с недостающим документом нет. "
        "Для случаев R70 с неизвестным составом сначала нужна позиция по выпуску в нужной фазе. "
        "Экономические условия, известные по исправленным денежным событиям, остаются отдельным входом права. "
        "Влияние на отбор и прогноз остается UNKNOWN. Сквозной расчет широкого рынка STOP",
        "",
        "[Причины](obstacle_causes.csv), [Парето](pareto.csv), [неизвестный состав R70](r70_unknown.csv), "
        "[сигнальные опоры](signal_support.csv), [очередь](queue.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    result = analyze(root / CYCLE / "shared")
    summary = summarize(root, result)
    out.mkdir(parents=True, exist_ok=False)
    for name in TABLES:
        rows = result[name]
        fields = list(rows[0]) if rows else EMPTY_FIELDS[name]
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows({
                key: UNKNOWN if value is None else value for key, value in row.items()
            } for row in rows)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary, result), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
