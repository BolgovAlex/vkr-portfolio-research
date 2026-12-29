"""Воспроизведение таблиц, главы и рисунка по дневным оценкам R94"""

import argparse
from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from figure import render
from study import BASE, PANEL_FIELDS, YEARS, Issue, calculate, one_book


AUTHOR_TESTS = 17


def display(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, ".12f")
    return value


def public(row):
    return {key: display(value) for key, value in row.items()}


def write_csv(path, rows, columns=()):
    fields = (*columns, *(field for field in dict.fromkeys(name for row in rows for name in row) if field not in columns))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(public, rows))


def log_bp(growth):
    with localcontext(prec=65):
        return (Decimal(growth.numerator) / Decimal(growth.denominator)).ln() * 10_000


def checks():
    dates = ("2020-01-02", "2020-01-03")
    window = {("2020", "CORE", "B"): dict(start=dates[0], end=dates[1], start_usd="100", end_usd="90")}
    initial = {("2020", "B", dates[0]): {"nav_usd": "100"}}
    records = {}
    for case, values in (("MISSING_CLOSE", initial),
                         ("BOUNDARY_NAV_CONFLICT", initial | {("2020", "B", dates[1]): {"nav_usd": "99"}})):
        try:
            one_book("2020", "CORE", "B", window, values, dates)
        except Issue as error:
            records[case] = dict(status=error.status, key=error.key, reason=str(error))
        else:
            raise AssertionError(f"Проба {case} принята")
    return records


def pp(value, digits=3):
    return format(value * 100, f".{digits}f").replace(".", ",") if value is not None else "UNKNOWN"


def chapter(tables):
    by_key = {(r["year"], r["window"], r["pair"]): r for r in tables["panel"]}
    annual = [r for r in tables["daily"] if r["window"] == "YEAR" and r["pair"] == "B-M"]
    lines = [
        "## Одновременная просадка и длительность отставания",
        "",
        "Может ли итоговый победитель по росту долго уступать сопернику? Сопоставлены три отдельных "
        "годовых опыта США прежней условной версии на данных разработки. В каждом YEAR исходный NAV "
        "равен 100 000 USD на книгу. Для CORE и частей знаменатель каждой книги равен ее собственному "
        "NAV на первом закрытии окна. Все сравнения ведутся по общим закрытиям с обеими границами",
        "",
        "Для книги x(t) = NAV(t) / NAV(a), где a - начало окна. Текущая просадка D(t) равна "
        "1 - x(t) / max x(s) по закрытиям от a до t. Для двух книг сравниваем D слева минус D справа "
        "на одной дате и отдельно x слева минус x справа. Строгое отставание длится до первого "
        "закрытия с равенством или преимуществом. Ничья прерывает последовательность. Дни считаются "
        "по числу закрытий включая начало и конец отставания. Первое строгое лидерство после эпизода "
        "учитывается отдельно. [Дневные значения](daily.csv), [эпизоды отставания](lag_episodes.csv)",
        "",
        "### Полные годы",
        "",
        "| Год | B-M в конце, п.п. | Макс. просадка B / M, % | B отставал | M отставал | Ничья |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year in YEARS:
        row = by_key[year, "YEAR", "B-M"]
        if row["status"] != "OK":
            lines.append(f"| {year} | {row['status']} |  |  |  |  |")
        else:
            lines.append(f"| {year} | {pp(row['end_capital_gap_q'])} | "
                         f"{pp(row['dd_left_q'])} / {pp(row['dd_right_q'])} | "
                         f"{row['left_behind_days']} | {row['right_behind_days']} | {row['equal_days']} |")
    lines.extend(["", "Итоговый лидер среди всех трех книг также уступал внутри года", "",
                  "| Год | Лидер | Соперник | Закрытий позади | Самая длинная серия | Макс. отставание, п.п. | Дата |",
                  "| --- | --- | --- | ---: | ---: | ---: | --- |"])
    for row in tables["year_winners"]:
        if row["status"] == "OK":
            lines.append(f"| {row['year']} | {row['winner']} | {row['alternative']} | {row['behind_days']} | "
                         f"{row['longest_behind_days']} | {pp(row['max_shortfall_q'])} | {row['max_shortfall_date'] or ''} |")
    example = by_key["2020", "YEAR", "B-M"]
    record = None
    if example["status"] == "OK":
        witness = next(row for row in annual if row["date"] == example["max_daily_dd_gap_date"])
        record = next((row for row in tables["year_winners"] if
                       (row["year"], row["winner"], row["alternative"]) == ("2020", "B", "M")), None)
        lines.extend([
            "",
            f"У B в 2020 году максимальная просадка составила {pp(example['dd_left_q'])}%, у M "
            f"{pp(example['dd_right_q'])}%. Разность этих максимумов равна "
            f"{pp(example['separate_max_dd_gap_q'])} п.п. На {witness['date']} B был ниже своего пика "
            f"на {pp(witness['dd_left_q'])}%, а M стоял на своем пике. Максимальная одновременная "
            f"разность B-M на этой дате равна +{pp(example['max_daily_dd_gap_q'])} п.п. "
            f"На {example['min_daily_dd_gap_date']} она достигла минимума "
            f"{pp(example['min_daily_dd_gap_q'])} п.п.",
        ])
    if example["status"] == "OK" and record is not None:
        lines.extend([
            "",
            f"B завершил 2020 год первым и уступал M {record['behind_days']} закрытий. "
            f"Длиннейшее отставание продолжалось {record['longest_behind_days']} закрытий "
            f"с {record['longest_start']} по {record['longest_end']}. Относительный капитал B "
            f"снова превысил M на {record['longest_strict_lead_date']}. "
            "Собственный максимум B восстановился раньше, 8 апреля, через 12 торговых переходов от дна. "
            "У M возврат к своему максимуму произошел 14 апреля, через 15 переходов. "
            "[Просадки и восстановления](drawdown_episodes.csv)",
        ])
    lines.extend([
        "",
        "![Разность B-M и просадки трех годовых окон](figure_b_m.svg)",
        "",
        "### Что меняет граница окна",
        "",
    ])
    reset = next((r for r in tables["boundaries"] if (r["year"], r["window"], r["pair"]) == ("2020", "4", "B-M")), None)
    if reset:
        lines.extend([
            f"На {reset['right_reset_date']} в начале части 4 просадка M от годового пика "
            f"{reset['right_year_peak_on_reset']} составляла {pp(reset['right_annual_dd_on_reset_q'])}%. "
            f"При сбросе пика на открывающую оценку части значение стало {pp(reset['right_local_dd_on_reset_q'])}%. "
            "Сам NAV на этой дате общий. Меняется точка отсчета. [Сравнение границ](boundaries.csv)",
            "",
        ])
    cut = next((r for r in tables["lag_boundary_cuts"] if
                (r["year"], r["window"], r["pair"], r["annual_end"]) == ("2020", "CORE", "B-M", "2020-12-31")), None)
    if cut:
        lines.extend([
            f"Годовой эпизод отставания M начался {cut['annual_start']} и длился {cut['annual_days']} "
            f"закрытий до конца доступного года. Только {cut['intersect_days']} из этих закрытий вошло "
            f"в CORE, еще {cut['cut_right_days']} осталось после его правой границы. Изменение базы в CORE "
            "может менять и знак отставания. Дата выхода из годового эпизода неизвестна. "
            "[Пересечения](lag_boundary_cuts.csv)",
            "",
        ])
    lines.extend([
        "B-H описывает смену прогноза внутри Келли, H-M сопоставляет Келли и Марковица на историческом "
        "прогнозе. В паре B-M меняются оба элемента сравнения. Просадки и длительности относятся "
        "к сохраненным дневным оценкам трех лет разработки. Применимость к будущему риску остается "
        "неизвестной. [Условия постановки](../../../PLAN.md)",
        "",
    ])
    return "\n".join(lines)


def run(root, out):
    tables, _, pairs, hashes = calculate(root)
    for row in tables["year_winners"]:
        if row["status"] == "OK":
            for key in ("winner", "alternative"):
                row[f"{key}_log_growth_bp"] = log_bp(row[f"{key}_growth_q"])
    counts = dict(sorted(Counter(row["status"] for row in tables["panel"]).items()))
    status = "STOP" if counts.get("STOP") else "UNKNOWN" if counts.get("UNKNOWN") else "OK"
    summary = dict(source_sha=BASE, input_sha256=hashes, author_tests=AUTHOR_TESTS, status=status,
                   panel_status=counts, rows={name: len(rows) for name, rows in tables.items()},
                   annual=[public(row) for row in tables["panel"] if row["window"] == "YEAR"],
                   year_winners=list(map(public, tables["year_winners"])),
                   annual_unrecovered_peak_episodes=sum(r["window"] == "YEAR" and r["is_window_max"] == 1
                                                        and r["recovery_status"] == "UNKNOWN"
                                                        for r in tables["drawdown_episodes"]),
                   annual_unrecovered_relative_episodes=sum(r["window"] == "YEAR" and r["exit_status"] == "UNKNOWN"
                                                            for r in tables["lag_episodes"]),
                   refusal_probes=checks(), scope="US_CONDITIONAL_DEVELOPMENT_DAILY_CLOSES")
    out.mkdir()
    for name, rows in tables.items():
        write_csv(out / f"{name}.csv", rows, PANEL_FIELDS if name == "panel" else ())
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(chapter(tables), encoding="utf-8")
    (out / "figure_b_m.svg").write_text(render(pairs), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        run(args.root.resolve(), args.out.resolve())
    except Issue as error:
        print(json.dumps(dict(status=error.status, key=error.key, reason=str(error)), ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
