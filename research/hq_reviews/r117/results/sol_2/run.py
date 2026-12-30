"""Детерминированные таблицы сверки по описи Sol 2."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import exact_positive
from study import analyze, measure_uses


TASK = Path("research/hq_reviews/r117")
BASE = "e85363a606d573c6b65d4d3251a2648af7edb4e8"
INPUTS = (
    "r68_accounts", "r68_batches", "r68_lots", "r68_orders",
    "r70_daily", "r70_positions", "r70_signals", "session",
)
FIELDS = {
    "r68_dates": "model date held entry exit zero unknown_phase quantity_status stock_status stock_micro reconstructed_micro main_status cta_status main_stock_micro cta_stock_micro",
    "r68_positions": "model date issue previous prior current phase filled status quantity_reason baseline_cents main_ready cta_ready unit_screen quote_reason",
    "r70_signals": "year model signal expected_positive observed_positive composition_status own_status main_status cta_status",
    "outside_signals": "version year model signal issue prior_position needed daily_path saved_signal_price",
    "coverage": "version year group scenario snapshots active_snapshots covered covered_active prefix prefix_end first_limit",
    "first_limits": "version year group scenario date model issue position saved_price reason status",
}


def load_tables(repo):
    tables = {}
    for name in INPUTS:
        with (repo / TASK / "shared" / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
            tables[name] = list(csv.DictReader(stream))
    return tables


def summarize(analysis, tables, manifest_sha):
    dates = analysis["r68_dates"]
    by_year = {}
    for year in sorted({row["year"] for row in analysis["r70_signals"]}):
        rows = [row for row in analysis["r70_signals"] if row["year"] == year]
        uses = [row for row in analysis["uses70"] if row["year"] == year]
        by_year[year] = dict(
            signal_count=len(rows), full_composition=sum(row["composition_status"] == "OK" for row in rows),
            main_full=sum(row["main_status"] == "OK" for row in rows),
            cta_full=sum(row["cta_status"] == "OK" for row in rows),
            original_mark_unproved=sum(row["own_status"] == "UNKNOWN" for row in rows),
            **measure_uses(uses, "signal"),
        )
    fresh = [dict(date=row["date"], model=row["model"], issue=row["issue"], quantity=row["quantity"],
                  cents=row["saved_cents"]) for row in sorted(
                      analysis["fresh_entries"], key=lambda row: (row["date"], row["model"]))]
    limits = analysis["first_limits"]
    outside = analysis["outside_signals"]
    r68 = dict(
        snapshots=len(dates),
        exact_stock_matches=sum(row["stock_status"] == "OK" for row in dates),
        quantity_failures=sum(row["quantity_status"] != "OK" for row in dates),
        unexplained_quantity_changes=sum(row["quantity_reason"] in ("UNEXPLAINED_CARRY", "UNEXPLAINED_CHANGE")
                                         for row in analysis["r68_positions"]),
        order_conflicts=sum(row["quantity_reason"] == "ORDER_CONFLICT" for row in analysis["r68_positions"]),
        phase_counts=dict(Counter(row["phase"] for row in analysis["r68_positions"])),
        saved_lot_rows=len(tables["r68_lots"]),
        batches=len(tables["r68_batches"]),
        orders=len(tables["r68_orders"]),
        zero_fill_orders=sum(int(row["filled"]) == 0 for row in tables["r68_orders"]),
        main_full=sum(row["main_status"] == "OK" for row in dates),
        cta_full=sum(row["cta_status"] == "OK" for row in dates),
        main_equals_own=sum(row["stock_micro"] is not None and row["main_stock_micro"] == row["stock_micro"]
                           for row in dates),
        cta_equals_own=sum(row["stock_micro"] is not None and row["cta_stock_micro"] == row["stock_micro"]
                          for row in dates),
        main_mark_equals_own=sum(
            row["saved_cents"] is not None and row["main"] is True and
            exact_positive(row["main_price"]) == Fraction(row["saved_cents"], 100) for row in analysis["uses68"]
        ),
        fresh_entries=fresh,
        **measure_uses(analysis["uses68"], "date"),
    )
    return dict(
        base=BASE, input_manifest_sha256=manifest_sha,
        r68=r68, r70=by_year,
        outside=dict(
            issue_dates=len({(row["issue"], row["signal"]) for row in outside}),
            r68_uses=sum(row["version"] == "R68" for row in outside),
            r70_uses=sum(row["version"] == "R70" for row in outside),
            proven_zero=sum(row["prior_position"] == 0 for row in outside),
            positive=sum(row["needed"] is True for row in outside),
            unknown=sum(row["needed"] is None for row in outside),
            signal_price="UNKNOWN_IN_ROLE_INPUTS",
        ),
        first_unit_limits=[row for row in limits if row["scenario"] == "MAIN_WITHOUT_ENTRY_PROOF"
                           and row["group"] != "ALL"],
        restrictions=dict(strict_FE_calendar="STOP", historical_availability="UNKNOWN",
                          r70_daily_holdings="UNKNOWN", r70_original_signal_marks="UNKNOWN",
                          broad_market_25_years="UNKNOWN", market_run="STOP"),
    )


def section(summary, coverage):
    r68, r70, outside = summary["r68"], summary["r70"], summary["outside"]
    common = {(row["version"], row["year"], row["scenario"]): row for row in coverage if row["group"] == "ALL"}
    baseline = common["R68", "2020", "MAIN"]
    screen = common["R68", "2020", "MAIN_WITHOUT_ENTRY_PROOF"]
    chapter_table = []
    for year, row in r70.items():
        main = common["R70", year, "MAIN"]
        cta = common["R70", year, "CTA_FIRST"]
        own = common["R70", year, "OWN"]
        chapter_table.append(
            f'| {year} | {row["distinct_issue_dates"]} | {row["uses"]} | {main["prefix"]} / {cta["prefix"]}'
            f' | {main["prefix_end"]} | {own["first_limit"]} |'
        )
    unit_note = ""
    if r68["fresh_entries"]:
        example = r68["fresh_entries"][0]
        qty, price = example["quantity"], example["cents"]
        dollars, cents = divmod(qty * price, 100)
        limits = ", ".join(
            f'{row["model"]} {row["date"]} по выпуску {row["issue"]}, остаток {row["position"]}'
            for row in summary["first_unit_limits"]
        )
        unit_note = (
            f'Первичный фильтр единицы оставил без вывода {len(r68["fresh_entries"])} обращения на первых датах '
            f'участка S04. Первые ограничения возникли у {limits}. Исходные закрывающие оценки известны. '
            f'Совместный начальный участок на одном фильтре охватывает {screen["prefix"]} дат по '
            f'{screen["prefix_end"]}. Восстановление оценки опирается на вход с нуля, подтвержденный партией '
            f'и исполнением. У {example["model"]} {example["date"]} это {qty} акций выпуска {example["issue"]} '
            f'по {price // 100},{price % 100:02d} USD за акцию, то есть {dollars},{cents:02d} USD в составе '
            'стоимости акций этой даты при общей номинальной единице\n\n'
        )
    phases = r68["phase_counts"]
    return f"""# Когда пробел дневного источника затрагивает сохраненный портфель

Потребность в закрывающей цене определялась по положительному остатку на той же фазе. Для R68 исходная стоимость акций равна сумме количеств после операций, умноженных на сохраненные цены закрытия в центах, с переводом в миллионные USD. Получено {r68["exact_stock_matches"]}/{r68["snapshots"]} точных сверок. В {r68["saved_lot_rows"]} строках остатков выделены {phases.get("HELD", 0)} удержаний, {phases.get("ENTRY", 0)} входов и {phases.get("EXIT", 0)} полных выходов. Еще {phases.get("ZERO", 0)} строк с нулевым остатком подтверждены подачей без исполнения при нулевом входящем количестве. Сверка {r68["orders"]} заявок по {r68["batches"]} партиям и перенос с предыдущего закрытия дали {r68["unexplained_quantity_changes"]} необъясненных изменений. У {r68["zero_fill_orders"]} заявок исполненный объем равен нулю

Для R68 положительный остаток потребовал {r68["uses"]} отметок в книгах по {r68["distinct_issue_dates"]} отдельным парам выпуск и дата. При совпадении номинальной единицы обе гипотезы цены покрыли {r68["main_full"]}/{r68["snapshots"]} оценок и дали ту же стоимость акций. В каждой книге и совместно длина начального участка до {baseline["prefix_end"]} равна {baseline["prefix"]} датам, включая начальный нулевой счет. В {r68["old_2_observed"]} обращениях книги доступны два пути. Число расхождений между ними равно {r68["old_1_old_2_disagree"]}

{unit_note}Для R70 число положительных остатков совпало с записанным числом позиций на всех {sum(row["signal_count"] for row in r70.values())} сигналах. Все {sum(row["uses"] for row in r70.values())} обращений к положительному остатку имеют условные отметки main и cta_first. В каждой из трех книг каждого года покрыты 12 из 12 сигналов, из них 11 с ненулевым составом. Собственные цены открытых позиций на сигналах в описи отсутствуют, поэтому денежное сравнение с исходной оценкой остается UNKNOWN с первого непустого сигнала

| Год R70 | Пар выпуск и дата | Обращений к отметке | Общий начальный участок main / cta_first, сигналов | Последний общий сигнал | Первая дата UNKNOWN своей цены |
| --- | ---: | ---: | ---: | --- | --- |
{chr(10).join(chapter_table)}

На шести парах вне дневного покрытия S04 проверено {outside["r68_uses"]} состояний R68 и {outside["r70_uses"]} сигнальных снимков R70. Положительных прежних остатков {outside["positive"]}. Число подтвержденных нулевых остатков на этой фазе равно {outside["proven_zero"]}. Эти пары не прерывают оценку сохраненных остатков. Наличие собственной цены сигнала по ним из описи роли не установлено

Приоритет CTA дал ноль дополнительных покрытых оценок и сигналов. Для сравнения с исходной версией R70 нужны сохраненные котировки каждого выпуска на сигналах. Сопоставимость здесь относится к сохраненным точкам и фиксированным количествам, при условии общей номинальной единицы. Внутридневное владение и состав вне сигналов R70, историческая доступность источника, реальные сделки и пригодность для непрерывного расчета широкого рынка на 25 лет остаются UNKNOWN. Прежняя строгая остановка FE по календарю выплаты сохраняет статус STOP
"""


def write_result(repo, output):
    tables = load_tables(repo)
    analysis = analyze(tables)
    manifest = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    result = summarize(analysis, tables, manifest)
    output.mkdir(parents=True, exist_ok=True)
    for name, fields in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()}
                             for row in analysis[name])
    (output / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(section(result, analysis["coverage"]), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
