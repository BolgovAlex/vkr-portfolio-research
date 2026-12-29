"""Материал для рукописи, защиты и автономной демонстрации R96"""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evidence import (
    ANNUAL, ARCHIVE_TEXT, BASE, BOOKS, BRIDGE, COMMON, COMPARISON, DRAWDOWNS, MONTHS, PANEL,
    ROLE, DEC30, DEC31, PAIRS, YEARS, calculate,
)


AUTHOR_TESTS = 15
CLAIMS = ("id", "scope", "period", "metric", "value", "unit", "source_path", "source_key", "limit")
BRIDGE_COLUMNS = (
    "pair", "common_date", "archive_final_date", "status", "reason",
    "archive_30_usd", "common_30_usd", "archive_31_usd", "version_change_usd", "last_day_usd",
    "common30_minus_archive31_usd", "archive_30_bp", "common_30_bp", "archive_31_bp", "version_change_bp",
    "last_day_bp", "published_last_day_bp", "common30_minus_archive31_bp", "archive_fee_bp", "common_fee_bp",
    "same_date_source", "archive_end_source",
)
LIMITS = [
    "Три самостоятельных старта условной архивной программы на данных разработки США",
    "Общая программа описывает один условный путь до 30.12.2020",
    "Разность версий на общей дате объединяет изменения модели счета и исходных условий",
    "Строгий допуск S01, рыночное преимущество и распределение годового риска остаются UNKNOWN",
]


def display(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Fraction):
        return str(value)
    return value


def public(value):
    if isinstance(value, dict):
        return {key: public(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [public(item) for item in value]
    return display(value)


def exact_number(value):
    if isinstance(value, Fraction):
        return format(value, ".12f")
    return display(value) if value is not None else "UNKNOWN"


def fmt(value, decimals=2, positive=False):
    if value is None:
        return "UNKNOWN"
    text = format(-value if value < 0 else value, f",.{decimals}f")
    prefix = "-" if value < 0 else "+" if value > 0 and positive else ""
    return prefix + text.replace(",", " ").replace(".", ",")


def annual_counts(annual):
    result = {}
    for pair in PAIRS:
        known = [r for (year, name), r in annual.items() if name == pair]
        result[pair] = dict(known=len(known), ahead=sum(r["annual_bp"] > 0 for r in known))
    return result


def claim_rows(data):
    claims = []

    def add(identity, scope, period, metric, value, unit, source, key, limit):
        claims.append(dict(id=f"sol_2_{identity}", scope=scope, period=period, metric=metric,
                           value=exact_number(value), unit=unit, source_path=source, source_key=key, limit=limit))

    for (year, pair), row in data["annual"].items():
        period = f"{row['start']}/{row['end']}"
        for field, column, unit in (("annual_usd", "annual_gap_usd", "USD"), ("annual_bp", "annual_bp", "б.п.")):
            add(f"{year}_{pair}_{field}", "ARCHIVE", period, f"{pair} {field}", row[field], unit,
                ANNUAL, f"year={year},pair={pair},field={column}", LIMITS[0])
        for model, side in ((row["left_model"], "left"), (row["right_model"], "right")):
            identity = f"{year}_{model}_nav"
            if any(item["id"] == f"sol_2_{identity}" for item in claims):
                continue
            add(identity, "ARCHIVE", row["end"], f"{model} конечный NAV", row[f"{side}_nav_usd"], "USD",
                BOOKS, f"year={year},model={model},field=last_usd", LIMITS[0])

    for pair, row in annual_counts(data["annual"]).items():
        add(f"{pair}_archive_years_ahead", "ARCHIVE", "2019/2021", f"{pair} архивных лет с положительным разрывом",
            row["ahead"] if row["known"] == len(YEARS) else None, "лет", ANNUAL,
            f"pair={pair},year=2019|2020|2021,field=annual_bp,count_positive", LIMITS[0])

    for (year, pair), view in data["views"].items():
        sample = f"{int(year)-1}-12-31/{year}-12-31"
        add(f"{year}_{pair}_mean", "ARCHIVE", sample, f"{pair} среднее за 12 месяцев",
            view.get("mean_bp"), "б.п./мес.", PANEL, f"year={year},pair={pair},field=mean_bp", LIMITS[0])
        if view.get("static_10bp_mean") is not None:
            add(f"{year}_{pair}_static10", "ARCHIVE", sample, f"{pair} при ставке 10 б.п.", view["static_10bp_mean"],
                "б.п./мес.", COMPARISON, f"year={year},pair={pair},field=charge_10_bp",
                "Статическая поправка к тем же записанным исполнениям")
        for month in view["months"]:
            add(f"{year}_{pair}_m{month['month']:02d}", "ARCHIVE", f"{month['start']}/{month['end']}",
                f"{pair} месячный вклад", month["diff_bp"], "б.п.", MONTHS,
                f"year={year},pair={pair},month={month['month']},field=diff_bp", LIMITS[0])

    for (year, model), row in data["drawdowns"].items():
        for name, field, unit in (("daily_pct", "daily_dd_q", "%"), ("monthly_pct", "monthly_dd_q", "%"),
                                  ("understatement_pp", "underestimate_q", "п.п.")):
            add(f"{year}_{model}_{name}", "ARCHIVE", f"{int(year)-1}-12-31/{year}-12-31", f"{model} {name}",
                row[name], unit, DRAWDOWNS, f"year={year},model={model},field={field},scale=100",
                "Максимальное снижение от пика по переданным закрытиям")

    bridge = {row["pair"]:row for row in data["bridge"]}
    for pair in PAIRS:
        row = bridge.get(pair, {})
        for key, scope, period, restriction in (
            ("archive_30", "ARCHIVE", DEC30, LIMITS[0]), ("common_30", "COMMON", DEC30, LIMITS[1]),
            ("version_change", "BRIDGE", DEC30, LIMITS[2]),
            ("last_day", "BRIDGE", f"{DEC30}/{DEC31}", "Дополнительное архивное закрытие"),
            ("common30_minus_archive31", "BRIDGE", f"{DEC30}/{DEC31}", "Разные календарные границы и версии"),
        ):
            for suffix, unit in (("usd", "USD"), ("bp", "б.п.")):
                field = f"{key}_{suffix}"
                add(f"2020_{pair}_{field}", scope, period, f"{pair} {field}", row.get(field), unit,
                    f"{ROLE}/output/bridge.csv", f"pair={pair},field={field}", restriction)

    common = data["common"]
    add("common_fee", "COMMON", f"2019-12-31/{DEC30}", "Комиссия за сторону",
        common["fee_bp"] if common else None, "б.п.", COMMON, "Комиссия составляет", LIMITS[1])
    add("common_initial_nav", "COMMON", "2019-12-31", "Начальный NAV каждой книги",
        common["start_usd"] if common else None, "USD", COMMON, "На одинаковые начальные", LIMITS[1])
    add("common_transitions", "COMMON", f"2019-12-31/{DEC30}", "Число переходов",
        common["transitions"] if common else None, "переходы", COMMON, "переходами между оценками", LIMITS[1])
    add("archive_fee", "ARCHIVE", f"2019-12-31/{DEC31}", "Комиссия за сторону",
        data["archive_fee_bp"], "б.п.", ARCHIVE_TEXT, "старая версия программы с комиссией", LIMITS[0])
    add("annual_risk", "COMMON", f"2019-12-31/{DEC30}", "Годовой риск VaR и ES", None, "статус",
        COMMON, "Для годовых VaR и ES адаптивной стратегии", LIMITS[3])
    return claims


def bridge_output(data):
    rows = {r["pair"]:r for r in data["bridge"]}
    common_rate = data["common"]["fee_bp"] if data["common"] else None
    for pair in PAIRS:
        row = rows.get(pair, dict(pair=pair, common_date=DEC30, archive_final_date=DEC31,
                                  status="UNKNOWN", reason="Сопоставление отсутствует"))
        yield dict(row, archive_fee_bp=data["archive_fee_bp"], common_fee_bp=common_rate,
                   same_date_source=f"{BRIDGE} pair={pair},date={DEC30}",
                   archive_end_source=f"{ANNUAL} year=2020,pair={pair},annual_gap_usd+annual_bp")


def manuscript(data, rows):
    bm = next(row for row in rows if row["pair"] == "B-M")
    lines = ["### Почему итог за 2020 год меняется при смене даты и версии программы?", ""]
    if bm["status"] != "OK":
        lines.extend([f"Сопоставление B-M имеет статус {bm['status']}. Независимые архивные оценки сохранены", "",
                      "[Таблица сопоставления](bridge.csv)", ""])
        return "\n".join(lines)
    old = data["annual"]["2020","B-M"]
    common = data["common"]
    common_text = (f"Общая программа прошла {common['transitions']} перехода до закрытия 30 декабря. "
                   if common else "Подробные условия общей программы остаются UNKNOWN. ")
    same_rate = data["archive_fee_bp"] is not None and common is not None and data["archive_fee_bp"] == common["fee_bp"]
    fee_text = (f"В обоих опубликованных расчетах комиссия равна {common['fee_bp']} б.п. на сторону. "
                if same_rate else "")
    lines.extend([
        "Полный архивный 2020 год включает закрытие 31 декабря. " + common_text
        + "Для отделения календарной границы сначала сравниваем программы на одной дате. "
        "Затем добавляем 31 декабря только прежней версии. " + fee_text
        + "Обе оценки относятся к разработке",
        "",
        f"При равном исходном капитале в 100 000 USD разность B-M в деньгах равна разности конечных NAV. "
        f"В архиве на 31 декабря вычитание {fmt(old['right_nav_usd'],6)} из {fmt(old['left_nav_usd'],6)} "
        f"дает {fmt(bm['archive_31_usd'],6,True)} USD. Логарифмический разрыв равен "
        f"10 000 × ln({fmt(old['left_nav_usd'],6)} / {fmt(old['right_nav_usd'],6)}), "
        f"то есть {fmt(bm['archive_31_bp'],2,True)} б.п. На предшествующем закрытии архивный "
        f"разрыв составлял {fmt(bm['archive_30_usd'],6,True)} USD. Последнее закрытие уменьшило "
        f"его на {fmt(-bm['last_day_usd'])} USD и {fmt(-bm['last_day_bp'],3)} б.п. логарифмического роста "
        f"На общей дате смена версии изменила разрыв на {fmt(bm['version_change_usd'],6,True)} USD "
        f"и {fmt(bm['version_change_bp'],3,True)} б.п.",
        "",
        "| Пара | Смена версии на 30.12, USD | Смена версии, лог. б.п. | Последний день архива, USD | Последний день, лог. б.п. |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for row in rows:
        rendered = [fmt(row.get(key), precision, True) for key, precision in
                    (("version_change_usd",6),("version_change_bp",3),("last_day_usd",2),("last_day_bp",3))]
        lines.append(f"| {row['pair']} | " + " | ".join(rendered) + " |")
    lines.extend([
        "",
        f"Итог общей программы {fmt(bm['common_30_usd'],2,True)} USD и "
        f"{fmt(bm['common_30_bp'],2,True)} б.п. относится к своему окну. Большую часть разницы "
        "между двумя опубликованными итогами B-M дает дополнительное архивное закрытие. "
        "Смена версии на общей дате отражает весь набор изменений в программе и предпосылках счета. "
        "Полученное тождество объясняет расхождение чисел, а рыночное преимущество и годовой риск "
        "по этим опытам остаются неизвестны",
        "",
        "[Сопоставление на одной дате и вклад 31 декабря](bridge.csv)",
        "",
    ])
    return "\n".join(lines)


def defense(data, rows):
    bm = next(row for row in rows if row["pair"] == "B-M")
    april = next((r for r in data["views"].get(("2020","B-M"), {}).get("months", []) if r["month"] == 4), None)
    dd = data["drawdowns"].get(("2020","B"))
    lines = ["# Как показать сравнение на защите", "",
             "1. Открыть demo.html локально и оставить пару B-M. На первом экране видны три отдельные архивные оценки. "
             "Кнопками годов показать смену знака между 2020 годом и соседними стартами",
             "2. В 2020 году выбрать апрель" + (f". Вклад месяца {fmt(april['diff_bp'],2,True)} б.п." if april else "")
             + (f" У B дневная просадка {fmt(dd['daily_pct'],3)}%, по месячным границам {fmt(dd['monthly_pct'],3)}%" if dd else ""),
             "3. Открыть сопоставление версий. Сначала сравнить две оценки на 30 декабря, затем прочитать вклад 31 декабря только в архиве",
             "",
             "## Вопрос комиссии",
             "",
             "Почему для B-M за 2020 год приведены две оценки? Объясняется ли расхождение комиссией?",
             ""]
    if bm["status"] == "OK":
        charge = "Ставка общей программы или архива остается UNKNOWN. "
        if bm["archive_fee_bp"] is not None and bm["archive_fee_bp"] == bm["common_fee_bp"]:
            charge = f"Комиссия в обоих расчетах {bm['archive_fee_bp']} б.п. на сторону. "
        lines.append(f"На 30 декабря архив дает {fmt(bm['archive_30_bp'],2,True)} б.п., общая программа "
                     f"{fmt(bm['common_30_bp'],2,True)} б.п. Разница версии на общей дате "
                     f"{fmt(bm['version_change_usd'],2,True)} USD. На следующем закрытии разность в архиве "
                     f"сократилась на {fmt(-bm['last_day_usd'])} USD до {fmt(bm['archive_31_usd'],2,True)} USD "
                     f"или {fmt(bm['archive_31_bp'],2,True)} б.п. " + charge +
                     "Ставка 10 б.п. на экране относится к статической поправке на тех же архивных исполнениях. "
                     "По этим условным путям будущий риск неизвестен")
    else:
        lines.append("Сопоставление B-M остается UNKNOWN. Показываем доступные архивные числа и границы расчета")
    lines.extend(["",
                  "[Автономная демонстрация](demo.html)", "",
                  "[Точные строки сравнения](bridge.csv)", "",
                  "[Отчет общей программы](../../../../r67/year3/ANNUAL_RESULT.md)", "",
                  "[Дневная и месячная просадки](../../../../r95/results/sol_2/output/drawdowns.csv)",
                  ""])
    return "\n".join(lines)


def html_payload(data, rows):
    annual = {f"{y}|{p}":r for (y,p),r in data["annual"].items()}
    views = {f"{y}|{p}":r for (y,p),r in data["views"].items()}
    dd = {f"{y}|{m}":dict(r) for (y,m),r in data["drawdowns"].items()}
    for row in dd.values():
        for key in ("daily_pct", "monthly_pct", "understatement_pp"):
            row[key] = format(row[key], ".12f")
    return public(dict(annual=annual, annual_counts=annual_counts(data["annual"]),
                       views=views, drawdowns=dd, bridges={r["pair"]:r for r in rows},
                       common=data["common"], archive_fee=data["archive_fee_bp"], status=data["status"]))


def write_csv(path, rows, columns):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(public, rows))


def run(root, out):
    data = calculate(root)
    rows = list(bridge_output(data))
    claims = claim_rows(data)
    payload = json.dumps(html_payload(data, rows), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    template = Path(__file__).with_name("demo_template.html").read_text(encoding="utf-8")
    if template.count("__R96_PAYLOAD__") != 1:
        raise ValueError("Шаблон должен иметь одну точку встраивания данных")
    demo = template.replace("__R96_PAYLOAD__", payload.replace("<", "\\u003c"))
    bm = rows[0]
    summary = dict(role="sol_2", status=data["status"], source_sha=BASE,
                   source_hashes=data["hashes"], author_tests=AUTHOR_TESTS,
                   findings=dict(bridge_B_M=public(bm), archived_pairs=len(data["annual"]),
                                 monthly_pairs=sum(len(v["months"]) for v in data["views"].values()),
                                 drawdown_books=len(data["drawdowns"]), claims=len(claims)),
                   limits=LIMITS, issues=data["issues"])
    out.mkdir()
    write_csv(out / "claims.csv", claims, CLAIMS)
    write_csv(out / "bridge.csv", rows, BRIDGE_COLUMNS)
    (out / "manuscript.md").write_text(manuscript(data, rows), encoding="utf-8")
    (out / "defense.md").write_text(defense(data, rows), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "demo.html").write_text(demo, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root.resolve(), args.out.resolve())
