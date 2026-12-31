"""Авторский расчет R132 на закрепленных входах"""

import csv
import json
import sys
from hashlib import sha256
from itertools import product
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r132 import feed
from r132.results.sol_2.api import BRANCH_DAY, MISSING_ENDS, NAV_TOL, VALUES, outcome_order, relative_error
from r132.results.sol_2.driver import (
    BOOKS, FAILURES, GRID, HORIZONS, CheckError, SolveBudget, branches, control, problem, require,
)
from r132.results.sol_2.report import make_report


BASE = "a04954ea33760c355d9052e21ffa094844bcd534"
R131_ACCEPTANCE = "f2266043dcfbf99beb201f0e2f02cfe438b004a5"
TASK = Path("research/hq_reviews/r132")
REFERENCE = Path("research/hq_reviews/r131/acceptance/output")


def accepted(repo):
    with (repo / REFERENCE / "summary.json").open(encoding="utf-8") as stream:
        summary = json.load(stream)
    with (repo / REFERENCE / "calendar.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    cal = {(row["day"], row["book"]): row for row in rows}
    keys = {(day, book) for day, _ in GRID for book in BOOKS}
    require(len(rows) == len(cal) and cal.keys() == keys, "ARCHIVE_CALENDAR_KEYS")
    observed = tuple(sorted({row["end"] for row in rows if int(row["missing"]) > 0}))
    require(observed == MISSING_ENDS and all(row["missing"] in ("0", "1") for row in rows), "ARCHIVE_MISSING_DATES")
    require(all(summary[mode]["months"] == months for _, months, mode in HORIZONS), "ARCHIVE_HORIZONS")
    return summary, cal


def zero_control(data, accepted_control):
    zero = (0,) * len(MISSING_ENDS)
    states = accepted_control["checkpoints"][feed.END]
    max_final_error = 0.0
    for book in BOOKS:
        expected = states[book]
        for kind, key in (("fixed", (zero, book)), ("adaptive", (0, book))):
            state = data[kind].get(key)
            if state is None:
                continue
            error = relative_error(state.nav, expected.nav)
            max_final_error = max(max_final_error, error)
            if error > NAV_TOL or state.months != expected.months or state.substitutions != expected.substitutions:
                data["issues"].append(problem(feed.LAST, "ZERO_HORIZON", CheckError("ZERO_CONTROL"), book, kind))
                del data[kind][key]
    data["max_error"]["zero_final_nav"] = max_final_error


def checked_control(repo, root) -> dict:
    try:
        summary, calendar = accepted(repo)
        return control(feed.records(root), feed.outcomes(root), summary, calendar)
    except FAILURES as error:
        return dict(checkpoints={}, issues=[problem(feed.FIRST, "CONTROL_INPUT", error)], max_error={}, signals=0, ready=0)


def execute(repo, root, budget):
    base = checked_control(repo, root)
    if base["issues"] or base["signals"] != 300 or base["ready"] != 235 or not all(
        len(base["checkpoints"].get(end, {})) == len(BOOKS) for end, _, _ in HORIZONS
    ):
        return base, dict(
            fixed={}, adaptive={}, issues=[problem(BRANCH_DAY, "BRANCH", CheckError("BASE_CONTROL"))],
            signals=0, vectors=tuple(product(VALUES, repeat=len(MISSING_ENDS))), first_changes={}, max_error={},
        )
    tail = GRID[feed.DAYS.index(BRANCH_DAY):]
    data = branches(
        feed.records(root, first=BRANCH_DAY), feed.outcomes(root, first=tail[0][1]),
        base["checkpoints"][BRANCH_DAY], budget, grid=tail,
    )
    zero_control(data, base)
    return base, data


def write_csv(name, rows):
    fields = list(rows[0]) if rows else ["order", "leaders", "pair_signs", "vectors", "min_nonzero"]
    with name.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            values = {k: "UNKNOWN" if v is None else v for k, v in row.items()}
            if "min_nonzero_for_switch" in row and row["strict_switches"] == 0 and row["stop"] == 0:
                values["min_nonzero_for_switch"] = "NONE"
            writer.writerow(values)


def fmt(value):
    return "UNKNOWN" if value is None else f"{value:,.2f}".replace(",", " ").replace(".", ",")


def section(result):
    grid, feedback = result["grid"], result["feedback"]
    orders = grid["order"]
    test = result["control"]
    intro = (
        f'Завершено {grid["book_results"]} из {grid["max_book_results"]} счетов по {grid["vectors"]} общим векторам. '
        f'По всем четырем книгам получены {orders["complete"]} итоговых порядков из {grid["vectors"]}. '
        f'Порядок FLAT - {orders["baseline"] or "UNKNOWN"}'
    )
    leaders = ", ".join(f'{book} на {row["vectors"]} из {orders["complete"]}' for book, row in
                        sorted(orders["leaders"].items(), key=lambda item: -item[1]["vectors"]))
    if orders["leader_switches"] is None:
        leader = "Смена лидера остается UNKNOWN до проверки общего контроля"
    elif orders["leader_switches"]:
        leader = (
            f'Единственный лидер сменился в {orders["leader_switches"]} из {orders["complete"]} общих векторов. '
            f'Минимум для смены лидера - {orders["min_nonzero_for_leader_switch"]} ненулевых замен'
        )
    else:
        leader = "Среди завершенных общих векторов смены единственного лидера нет"
    table = [
        "| Пара | FLAT, б.п. | Минимум | Максимум | Минус / ничья / плюс | Смена знака | Мин. замен |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["pairs"]:
        histogram = f'{row["negative"]} / {row["tie"]} / {row["positive"]}'
        flips = row["strict_switches"] if row["strict_switches"] is not None else "UNKNOWN"
        need = row["min_nonzero_for_switch"] if row["min_nonzero_for_switch"] is not None else ("нет" if row["complete"] == row["total"] else "UNKNOWN")
        table.append(
            f'| {row["pair"]} | {fmt(row["control_bps"])} | {fmt(row["min_bps"])} | {fmt(row["max_bps"])} | '
            f'{histogram} | {flips} | {need} |'
        )
    matrix = [
        "| Постоянная замена | H | B | M | E | Управляемый порядок |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for label in ("LOSS", "FLAT", "DOUBLE"):
        changes = [r for r in feedback["books"] if r["case"] == label]
        navs = {row["book"]: row["nav"] for row in changes if row["nav"] is not None}
        ranked = "UNKNOWN"
        if len(navs) == len(BOOKS):
            order, _, signs = outcome_order(navs)
            ranked = " > ".join(order) if 0 not in signs else "Численная ничья"
        effects = " | ".join(fmt(row["difference_vs_fixed_usd"]) for row in changes)
        matrix.append(f"| {label} | {effects} | {ranked} |")
    notice = (
        "Управляемый нулевой контроль сошелся с исходным счетом по целям и капиталу"
        if feedback["zero_status"] == "OK" else
        "Статус нулевого управляемого контроля STOP. Сравнение обратной связи остается условным"
    )
    em = next(row for row in result["pairs"] if row["pair"] == "E/H")
    witness = ""
    if em["complete"] == em["total"] and em["strict_switches"] and em["max_attained"] == 1:
        counts = em["max_patterns"].replace("/", " / ")
        witness = (
            f'В достигающем верхней границы E/H векторе счетчики потерь, нулей и удвоений равны {counts}. '
            f'Преимущество E над H в этой точке - {fmt(em["max_bps"])} б.п. по логарифмической мере. '
        )
    b = next(row for row in feedback["books"] if row["case"] == "DOUBLE" and row["book"] == "B")
    earliest = ""
    if b["difference_vs_fixed_usd"] is not None and b["first_target_vs_fixed"] not in (None, "NONE"):
        earliest = (
            f'При удвоениях первая отличающаяся цель B появилась {b["first_target_vs_fixed"]}, '
            f'расхождение NAV стало заметно на закрытии {b["first_nav_end_vs_fixed"]}. '
        )
    m = {row["case"]: row["substitutions"] for row in feedback["books"] if row["book"] == "M"}
    substitution = ""
    if all(m.get(label) is not None for label in ("LOSS", "FLAT", "DOUBLE")):
        substitution = (
            f'У M число подстановок по положительным целям составило {m["FLAT"]} в нулевом варианте, '
            f'{m["LOSS"]} при полной потере и {m["DOUBLE"]} при удвоении. '
        )
    return f"""# Чувствительность порядка к пяти пропускам

Контроль восстановлен со 100 000 USD на каждую книгу. Проверено {test["signals"]} сигналов, из них {test["ready"]} с допуском к акциям. Общий префикс заканчивается 28.06.2019. На каждом из пяти следующих закрытий с пробелом неизвестен исход одной бумаги. Для всех четырех книг применяется один вектор подстановок. Значения сетки - полная потеря, нулевое изменение и удвоение. Сохраняются целевые доли после затрат R131, собственные остатки и комиссия 3 б.п. на сторону

{intro}. {leader}. Распределение лидеров - {leaders or "UNKNOWN"}. Всего в {orders["strict_switches"] if orders["strict_switches"] is not None else "UNKNOWN"} векторах изменилась хотя бы одна строгая парная связь с FLAT

{chr(10).join(table)}

{witness}Разность равна натуральному логарифму отношения конечных капиталов первой и второй книги пары, умноженному на 10 000. Ничья лежит в полосе от -0,0001 до +0,0001 б.п. включительно. Знаменатели по каждой паре и счетчики составов достигающих векторов даны в pairs.csv. Числа описывают сетку, заданную до расчета

В трех постоянных вариантах у каждой книги исходные цели и расходы на 28.06.2019 совпадают. После оценки 31.07.2019 идет собственное продолжение. По {feedback["new_signals_per_variant"]} следующих сигналов на вариант, число вызовов решателя - {feedback["solve_calls"]} из {feedback["solve_limit"]} допустимых. Для E применены равные доли. {notice}

Разница конечных капиталов управляемого и механического счетов на том же векторе, USD

{chr(10).join(matrix)}

{earliest}{substitution}Сопоставление с управляемым нулевым вариантом, первые даты различия целей и капитала, оборот и расходы находятся в feedback.csv и feedback_pairs.csv. Три пересчитанных продолжения характеризуют реакцию только на постоянные замены. Исторический исход этих пяти позиций и доступность версий остаются UNKNOWN. Фактическое исполнение имеет статус STOP
"""


def main(repo, output, root):
    budget = SolveBudget()
    base, data = execute(repo, root, budget)
    summary, tables = make_report(base, data, budget, MISSING_ENDS)
    summary.update(base=BASE, archive=R131_ACCEPTANCE,
                   input_manifest_sha256=sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest())
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_csv(output / (name + ".csv"), rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True,
                                                     allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    print(summary["status"], f'{budget.calls.total()}/{budget.limit}')
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R132_DATA")
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
