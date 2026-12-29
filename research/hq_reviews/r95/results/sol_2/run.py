"""Воспроизведение месячной диагностики и автономного экрана R95"""

import argparse
from collections import Counter
import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from exclusions import DELTA_BP, exclusion_minima
from monthly import BASE, PANEL, YEARS, Issue, calculate, positive


AUTHOR_TESTS = 17
TEMPLATE = Path(__file__).with_name("months_template.html")


def value(amount):
    if isinstance(amount, Decimal):
        return format(amount, ".12f")
    if isinstance(amount, Fraction):
        return str(amount)
    return amount


def public(row):
    return {key: value(amount) for key, amount in row.items()}


def write_csv(path, rows, leading=()):
    fields = (*leading, *(key for key in dict.fromkeys(k for row in rows for k in row) if key not in leading))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(public, rows))


def html(tables):
    drawdowns = {(row["year"], row["model"]): row for row in tables["drawdowns"]}
    result = {}
    for stat in tables["panel"]:
        year, pair = stat["year"], stat["pair"]
        view = {name: [public(r) for r in tables[table] if (r["year"], r["pair"]) == (year, pair)]
                for name, table in (("months", "months"), ("filters", "sensitivity"), ("witnesses", "witnesses"))}
        view.update(stats=public(stat), drawdowns=[])
        for model in pair.split("-"):
            raw = drawdowns.get((year, model), {})
            row = dict(model=model, daily_trough=raw.get("daily_trough"), daily_trough_sampled=raw.get("daily_trough_sampled"))
            for key, field in (("daily_pct", "daily_dd_q"), ("monthly_pct", "monthly_dd_q"), ("underestimate_pp", "underestimate_q")):
                q = raw.get(field)
                row[key] = format(100 * q, ".12f") if q is not None else None
            view["drawdowns"].append(row)
        result[f"{year}|{pair}"] = view
    encoded = json.dumps(dict(delta_bp=value(DELTA_BP), views=result), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return TEMPLATE.read_text(encoding="utf-8").replace("__R95_JSON__", encoded.replace("<", "\\u003c"))


def probe_statuses():
    probes = {}
    for case, nav in (("MISSING_NAV", ""), ("NONPOSITIVE_NAV", "0")):
        try:
            positive(nav, case)
        except Issue as error:
            probes[case] = dict(status=error.status, key=error.key, reason=str(error))
        else:
            raise AssertionError(f"Проба {case} принята")
    summary, witnesses = exclusion_minima([Fraction(201, 200)] * 12)
    if witnesses or not all(row["status"] == "IMPOSSIBLE" for row in summary):
        raise AssertionError("Постоянные вклады не могут изменить среднее")
    probes["CONSTANT_MONTHS"] = dict(status="IMPOSSIBLE", proof="SINGLE_MONTH_EXTREMA")
    return probes


def num(number, digits=3, show_positive=False):
    if number is None:
        return "UNKNOWN"
    return ("+" if show_positive and number > 0 else "") + format(number, f".{digits}f").replace(".", ",")


def section(tables):
    panel = {(row["year"], row["pair"]): row for row in tables["panel"]}
    sensitivity = {(r["year"], r["pair"], r["criterion"]): r for r in tables["sensitivity"]}
    annual = tables["across_years"]
    dd = {(row["year"], row["model"]): row for row in tables["drawdowns"]}
    lines = [
        "## Что меняют отдельные месяцы в годовом сравнении",
        "",
        "На трех отдельных годах разработки США 2019, 2020 и 2021 сопоставлены 12 календарных месяцев "
        "прежней условной версии. Каждый месяц идет от последнего закрытия предыдущего месяца до последнего "
        "закрытия текущего, с начальным NAV 100 000 USD на книгу в каждом году. Пара B-M сравнивает "
        "Келли с бустингом и календарного Марковица. B-H выделяет смену прогноза внутри Келли, "
        "H-M сопоставляет методы на историческом прогнозе",
        "",
        "Для месяца вычисляем точное отношение двух простых множителей капитала "
        "(NAV слева на конце / NAV слева на входе) / (NAV справа на конце / NAV справа на входе). "
        "Его натуральный логарифм умножаем на 10 000. Произведение месячных отношений равно "
        "годовому отношению, сумма логарифмов равна годовому логарифмическому разрыву. "
        f"Годовой порог 0,5% соответствует δ = {num(DELTA_BP,6)} б.п. в среднем за месяц. "
        "[Месячные вклады и исключение по одному месяцу](months.csv)",
        "",
        "| Год | B-M, б.п. на месяц | B-H, б.п. на месяц | H-M, б.п. на месяц | Положительных месяцев B-M |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for year in YEARS:
        b_m, b_h, h_m = (panel[year, pair] for pair in ("B-M", "B-H", "H-M"))
        means = [num(row.get("mean_bp"), show_positive=True) for row in (b_m,b_h,h_m)]
        lines.append(f"| {year} | " + " | ".join(means) + f" | {b_m.get('left_positive_months', '')} |")
    bm = next(row for row in annual if row["pair"] == "B-M")
    lines.extend([""])
    if bm["status"] == "OK":
        lines.extend([
            f"Среднее трех годовых средних B-M при равных весах равно {num(bm['equal_year_mean_bp'])} б.п. "
            f"на месяц при годовом диапазоне средних от {num(bm['min_year_mean_bp'])} до "
            f"{num(bm['max_year_mean_bp'], show_positive=True)} б.п. H-M положительна во всех трех стартах "
            "и ни в одном не достигает +δ. [Средние по годам](across_years.csv)",
            "",
        ])
    witness = next((r for r in tables["witnesses"] if (r["year"], r["pair"], r["criterion"]) ==
                    ("2020", "B-M", "SIGN")), None)
    if witness:
        april = next(row for row in tables["months"] if (row["year"], row["pair"], row["month"]) == ("2020","B-M",4))
        lines.extend([
            "### Чувствительность к исключению",
            "",
            f"В 2020 году разность B-M за все месяцы составляет {num(panel['2020','B-M']['mean_bp'], show_positive=True)} "
            f"б.п. на месяц. Между {april['start']} и {april['end']} вклад апреля равен "
            f"{num(april['diff_bp'], show_positive=True)} б.п. Апрель - единственный одиночный набор, "
            f"который меняет знак. На оставшихся {witness['remaining_count']} месяцах среднее "
            f"равно {num(witness['retained_mean_bp'])} б.п. В 2019 и 2021 годах для смены знака "
            "B-M нужны как минимум два исключения. Для перехода выше отрицательного порога "
            "в 2019 достаточно исключить апрель или июнь. В 2021 выше положительного порога "
            "выводит единственная минимальная пара, январь и октябрь. Остаточное среднее "
            "равно +6,507 б.п. на месяц",
            "",
            "Для каждого непустого остатка с n месяцами отношение в степени 12 сравнивается с "
            "1,005 в степени n и с обратной величиной. Так равенство на пороге определяется без "
            "округления логарифмов. Перебор идет по числу исключений, на первой достигнутой "
            "мощности сохраняются все наборы. Если крайние одиночные месяцы сохраняют исходное "
            "сравнение, любое среднее лежит между ними и изменить его нельзя. Основная оценка "
            "включает все месяцы. [Границы чувствительности](sensitivity.csv), [все минимальные наборы](witnesses.csv)",
            "",
        ])
    b = dd.get(("2020","B"))
    if b and b["status"] == "OK":
        missed = sum(row["daily_trough_sampled"] == 0 for row in dd.values())
        lines.extend([
            "### Как месячная сетка скрывает просадку",
            "",
            "Просадка на закрытии равна единице минус отношение NAV к достигнутому пику. "
            "Сравниваем одинаковое правило на полной дневной шкале и на 13 границах, включая "
            f"начало. Дневное дно отсутствует на месячной шкале у {missed} из 9 книг. "
            f"В B за 2020 год дневная просадка достигла {num(100*b['daily_dd_q'])}% на {b['daily_trough']}. "
            f"По границам месяцев получилось {num(100*b['monthly_dd_q'])}% с дном {b['monthly_trough']}. "
            f"Недооценка составляет {num(100*b['underestimate_q'])} п.п. [Просадки](drawdowns.csv)",
            "",
        ])
    lines.extend([
        "Описательная проверка относится к известным годам разработки. Исключения показывают, "
        "какие месяцы влияют на вывод. Переносимость на независимый рынок и годовой риск "
        "остаются неизвестны. [Интерактивное приложение](months.html)",
        "",
    ])
    return "\n".join(lines)


def run(root, out):
    tables, hashes = calculate(root)
    counts = dict(sorted(Counter(row["status"] for row in tables["panel"]).items()))
    status = "STOP" if counts.get("STOP") else "UNKNOWN" if counts.get("UNKNOWN") else "OK"
    report = dict(source_sha=BASE, input_sha256=hashes, author_tests=AUTHOR_TESTS, status=status,
                  delta_bp=value(DELTA_BP), panel_status=counts, rows={name: len(rows) for name, rows in tables.items()},
                  panel=list(map(public, tables["panel"])), across_years=list(map(public, tables["across_years"])),
                  sensitivity=list(map(public, tables["sensitivity"])), refusal_probes=probe_statuses(),
                  scope="US_ARCHIVED_DEVELOPMENT_CALENDAR_MONTHS", strict_S01="UNKNOWN")
    out.mkdir()
    for name, rows in tables.items():
        write_csv(out / f"{name}.csv", rows, PANEL if name == "panel" else ())
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(tables), encoding="utf-8")
    (out / "months.html").write_text(html(tables), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        run(args.root.resolve(), args.out.resolve())
    except Issue as error:
        print(json.dumps(dict(status=error.status,key=error.key,reason=str(error)),ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
