"""Публичный повтор R107 Sol 4 по опубликованным помесячным численностям."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from breadth_analysis import (
    COUNT_FIELDS, DEPTHS, HORIZONS, THRESHOLDS, aligned_months, annual_statistics, horizon_outputs,
)

R107 = Path("research/hq_reviews/r107")
BASE = "41c6a3e63de62241b6c69bc1e7a25a1d239f1636"
BREADTH_FIELDS = ("years", "depth", "months", "pairs", "minimum", "outside_lower")


def read_rows(root):
    with (root / R107 / "shared/breadth.csv").open(newline="", encoding="utf-8") as file:
        for record in csv.DictReader(file):
            counts = {}
            for field in COUNT_FIELDS:
                text = record.get(field)
                if text not in (None, "") and (not text.isascii() or not text.isdigit()):
                    raise ValueError(f"STOP недопустимый счетчик {field}")
                counts[field] = int(text) if text not in (None, "") else None
            yield {**{field: record.get(field) for field in ("ym", "signal", "return_month")}, **counts}


def csv_output(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def integer_text(value):
    return f"{value:,}".replace(",", " ") if value is not None else "UNKNOWN"


def percent_text(value):
    return f"{float(100 * Fraction(value)):.2f}".replace(".", ",") + "%" if value is not None else "UNKNOWN"


def render_section(summary, lengths):
    snapshots = {(r["years"], r["scope"], r["depth"]): r for r in summary["conditional_bounds"]}
    cases = {(r["years"], r["scope"], r["from_depth"], r["to_depth"]): r for r in summary["history_cost"]}
    runs = {(r["years"], r["scope"], r["depth"], r["threshold"]): r for r in lengths}
    whole, mask = "WHOLE_WINDOW", "FULL_CALENDAR_MASK"
    first = snapshots[25, whole, 62]
    masked = snapshots[50, mask, 62]
    last = snapshots[50, whole, 62]
    extra_month = cases[25, whole, 61, 62]
    long_change = cases[25, whole, 12, 61]
    changes50 = [cases[50, whole, a, b] for a, b in ((12, 61), (61, 62))]
    lost_year = runs[50, whole, 62, 3000]
    kept_year = runs[50, whole, 61, 3000]
    high_threshold = runs[50, whole, 62, 5000]
    masked_years = runs[50, mask, 1, 500]["full_calendar_years_to_end"]
    minima = []
    compared = []
    for years in HORIZONS:
        widths = " | ".join(integer_text(snapshots[years, whole, depth]["minimum"]) for depth in DEPTHS)
        minima.append(f"| {years} | {widths} |")
        row = snapshots[years, whole, 62]
        compared.append(
            f"| {years} | {integer_text(row['months'])} | {integer_text(row['pairs'])} | "
            f"{integer_text(row['outside_lower'])} | {integer_text(row['x60_resource_pairs'])} | "
            f"{integer_text(row['price_deficit_lower'])} |"
        )
    duration_table = []
    for limit in THRESHOLDS:
        cells = []
        for depth in DEPTHS:
            row = runs[50, whole, depth, limit]
            boundary = row["first_break_return_month"] or "край окна"
            result = row["full_calendar_years_to_end"] if row["duration_status"] != "UNKNOWN" else "UNKNOWN"
            cells.append(f"{result} ({boundary})")
        duration_table.append(f"| {integer_text(limit)} | " + " | ".join(cells) + " |")
    thresholds = "\n".join(duration_table)
    min_table = "\n".join(minima)
    count_table = "\n".join(compared)
    return f"""# Ширина панели США и обеспеченность ценовой историей

Единица ширины - ключ PERMNO на одном месяце сигнала. Группы n1, n12, n61 и n62 требуют соответственно 1, 12, 61 или 62 последовательных месяцев со строкой, включая текущий месяц. В окне n62 самая ранняя требуемая строка приходится на t-61. Для формирования истории учет начинается в ноябре 1966. Для ширины на каждом сигнале используются строки с месяцем не позже этого сигнала. Пригодность дневных цен и меток прогноза остается отдельным условием. Суммы по месяцам измеряют пары сигнала и ключа. Число уникальных ключей за период требует данных о совпадениях между месяцами

## Ширина и непрерывность до декабря 2021

| Горизонт, лет | Минимум n1 | Минимум n12 | Минимум n61 | Минимум n62 |
| ---: | ---: | ---: | ---: | ---: |
{min_table}

Для каждого порога идем назад от декабря 2021, останавливаемся на первом месяце управления с числом ключей ниже порога и считаем только полные календарные годы. В таблице число полных лет, в скобках месяц разрыва. При пометке «край окна» проверены все 600 месяцев

| Требуется ключей | n1 | n12 | n61 | n62 |
| ---: | --- | --- | --- | --- |
{thresholds}

В 25-летнем окне переход от 12 к 61 месяцу сокращает объем с {integer_text(long_change['pairs_before'])} до {integer_text(long_change['pairs_after'])} пар. Потеря составляет {integer_text(long_change['lost_pairs'])}, или {percent_text(long_change['lost_share_exact'])} исходного объема n12. При требовании еще одного месяца теряется {integer_text(extra_month['lost_pairs'])}, или {percent_text(extra_month['lost_share_exact'])} пар n61. На 50-летнем окне две потери составляют {integer_text(changes50[0]['lost_pairs'])} и {integer_text(changes50[1]['lost_pairs'])} пар

Дополнительный месяц меняет и непрерывность. При пороге 3 000 первый разрыв смещается с {kept_year['first_break_return_month']} на {lost_year['first_break_return_month']}. Поэтому полных лет остается {lost_year['full_calendar_years_to_end']} вместо {kept_year['full_calendar_years_to_end']}. При пороге 5 000 и n62 полных лет {high_threshold['full_calendar_years_to_end']}, первый разрыв в {high_threshold['first_break_return_month']}

## Границы пересечения и обеспеченности ценовыми рядами

Пусть n - число ключей панели на месяце, m - полный members индексной реконструкции. Условие сопоставления допускает максимум один ключ панели на строку списка. Тогда число совпавших ключей не превосходит min(n, m). Число ключей вне списка лежит от max(0, n-m) до n. Для длинной истории из панели по-прежнему вычитается полный members до отбора по ценам. Если одна строка списка описывает несколько выпусков на той же дате, нижняя граница требует пересмотра

Число сопоставляемых ценовых рядов X60 не превосходит x, размера доступного ресурса X60. Если каждая из его строк покрывает максимум один ключ панели, дефицит относительно этого ресурса лежит от max(0, n-x) до n. Обе границы считаются на каждом сигнале и затем суммируются. При четырех ключах панели, трех строках списка и двух строках X60 максимальное совпадение оставляет один ключ вне индекса и два без связи с X60. При тех же размерах все четыре ключа могут отсутствовать в списке. Значит, из численностей не следует фактическое пересечение

| Горизонт, лет | Месяцы | Пар n62 | Нижняя граница вне индекса | Ресурс X60 | Нижняя граница дефицита X60 |
| ---: | ---: | ---: | ---: | ---: | ---: |
{count_table}

Условная верхняя граница вне индекса и дефицита X60 в каждом из этих окон равна полному числу пар n62. Для 25 лет ресурс X60 покрывает максимум {percent_text(first['max_compatible_price_match_share_exact'])} объема n62. К нижней оценке дефицита не прибавляются пропуски внутри списка, поскольку размер ресурса уже ограничен числом X60

Календарная маска окон, полностью помещающихся в ресурс с 1990 года, охватывает {masked['months']} месяцев из {last['months']} в 50-летнем окне. Первый месяц управления в маске - {masked['first_return_month']}. Число пар n62 на этих датах равно {integer_text(masked['pairs'])}, число строк X60 равно {integer_text(masked['x60_resource_pairs'])}. Без соответствия этому ресурсу остается не менее {integer_text(masked['price_deficit_lower'])} пар при условии единственности. В пределах маски имеется не более {masked_years} полных календарных лет для любого из рассмотренных порогов. Ограничение относится к выполнению правил проверки покрытых дат. Фактическое качество, доступность и сопоставимость цен остаются UNKNOWN

Для реального счета потребуется датированная связь PERMNO с ценовым рядом того же выпуска с границами эффективного периода и временем доступности связи. По этому соответствию проверяются класс, площадка, история смен идентификаторов и ценовые наблюдения на всех нужных сессиях. Из даты сигнала в архивном агрегате нельзя установить время публикации панели. Результат по ширине описывает наблюдаемую панель. Полный состав торгуемых акций и цены вне реконструкции остаются UNKNOWN. Пройденных лет широкого счета в R107 нет, рыночный расчет STOP

## Источник

Andrew Y. Chen и Tom Zimmermann, Open Source Cross-Sectional Asset Pricing, Critical Finance Review 11(2), 2022, с. 207-264. Использован агрегат ключевых полей архивного выпуска Open Source Asset Pricing 2022.03, объект OpenSourceAP/CrossSection на ревизии 70893a9868a772cb1f945b22545e59aee5b0fad1. Предположение о физическом окончании поставки в декабре 2021 получило STOP при проверке метаданных. Выводы относятся к опубликованным обезличенным численностям после временного фильтра [Происхождение агрегата](../../../README.md#происхождение-данных)
"""


def run(root, out):
    monthly = aligned_months(read_rows(root))
    bounds, lengths, losses = horizon_outputs(monthly)
    yearly = annual_statistics(monthly)
    main = [{name: row[name] for name in BREADTH_FIELDS} for row in bounds if row["scope"] == "WHOLE_WINDOW"]
    manifest = R107 / "sol_4.sha256"
    summary = {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "panel_vintage": "Open Source Asset Pricing 2022.03",
        "source_physical_end_claim": "STOP", "market_status": "UNKNOWN",
        "wide_market_run": "STOP", "wide_market_account_years": 0,
        "actual_panel_index_intersection": "UNKNOWN", "actual_panel_x60_intersection": "UNKNOWN",
        "decision_months": len(monthly), "first_signal_month": "1971-12", "last_signal_month": "2021-11",
        "conditional_matching_assumptions": {
            "status": "ASSUMED_FOR_BOUNDS",
            "panel_keys_per_members_row_at_most": 1,
            "panel_keys_per_x60_row_at_most": 1,
        },
        "conditional_bounds": bounds, "history_cost": losses,
        "duration_all_50_years": [row for row in lengths if row["years"] == 50],
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (
        ("breadth.csv", main), ("monthly.csv", monthly), ("annual.csv", yearly),
        ("conditional_bounds.csv", bounds), ("duration.csv", lengths), ("history_cost.csv", losses),
    ):
        csv_output(out, name, result)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, lengths), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
