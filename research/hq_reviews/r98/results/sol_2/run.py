"""Публикация общего отрезка, таблицы эффектов и автономного приложения"""

import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from study import MODELS, RATES, START_NAV, YEARS, analyze, common_domain, logarithm_bp, read_archive, tape


BASE = "ee24c14effe6d0ffd8aee71499e158b8cfa88184"
MICRO = 1_000_000


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def reason_code(case):
    return "|".join(f"{r['model']}/{r['check']}/{r['status']}" for r in case["reasons"]) or "NONE"


def prefix_row(case, model):
    book = case["books"][model]
    base, after = book["base"], book["adjusted"]
    return dict(
        year=case["year"], model=model, bp=case["bp"], through=case["through"], transitions=case["transitions"],
        first_block_date=case["first_block_date"], reason=reason_code(case),
        base_nav_micro=base["nav_micro"] if base is not None else None,
        nav_micro=after["nav_micro"] if after is not None else None,
        peak=after["peak"] if after is not None else None, trough=after["trough"] if after is not None else None,
        drawdown=after["drawdown"] if after is not None else None, log_bp=after["log_bp"] if after is not None else None,
        status=case["status"],
    )


def effects_row(case, model):
    book = case["books"][model]
    full, base, after = (book[key] for key in ("full_base", "base", "adjusted"))
    row = dict(
        **prefix_row(case, model), full_transitions=case["total_transitions"],
        lost_transitions=case["total_transitions"] - case["transitions"],
        submission_complete_through=case["record_coverage"]["through"],
        submission_complete_transitions=case["record_coverage"]["transitions"],
        first_missing_submission_date=case["record_coverage"]["first_missing_date"],
        full_base_nav_micro=full["nav_micro"], full_base_peak=full["peak"], full_base_trough=full["trough"],
        full_base_drawdown=full["drawdown"], full_base_log_bp=full["log_bp"],
        base_change_micro=None, adjusted_change_micro=None, window_nav_effect_micro=None,
        added_cost_micro=None, cost_nav_effect_micro=None, buy_extra_micro=book["buy_extra_micro"],
        sell_extra_micro=book["sell_extra_micro"], base_peak=None, base_trough=None, base_drawdown=None,
        window_drawdown_effect=None, cost_drawdown_effect=None, base_log_bp=None,
        window_log_effect_bp=None, cost_log_effect_bp=None,
    )
    if base is not None:
        cost = book["buy_extra_micro"] + book["sell_extra_micro"]
        if base["nav_micro"] - after["nav_micro"] != cost:
            raise ValueError(f"{case['year']}/{model}/{case['bp']} - не сошлась поправка к NAV")
        row.update(
            base_change_micro=base["delta_nav_micro"], adjusted_change_micro=after["delta_nav_micro"],
            window_nav_effect_micro=base["nav_micro"] - full["nav_micro"], added_cost_micro=cost,
            cost_nav_effect_micro=-cost,
            base_peak=base["peak"], base_trough=base["trough"], base_drawdown=base["drawdown"],
            window_drawdown_effect=str(Fraction(base["drawdown"]) - Fraction(full["drawdown"])),
            cost_drawdown_effect=str(Fraction(after["drawdown"]) - Fraction(base["drawdown"])),
            base_log_bp=base["log_bp"], window_log_effect_bp=logarithm_bp(full["nav_micro"], base["nav_micro"]),
            cost_log_effect_bp=logarithm_bp(base["nav_micro"], after["nav_micro"]),
        )
    return row


def compact(case):
    keep = {key: value for key, value in case.items() if key != "books"}
    keep["books"] = {
        model: {key: value for key, value in book.items() if key != "path_nav"} for model, book in case["books"].items()
    }
    return keep


def json_text(value, pretty=False):
    return json.dumps(value, ensure_ascii=False, indent=2 if pretty else None, allow_nan=False,
                      separators=None if pretty else (",", ":"))


def usd(value):
    return f"{Decimal(value) / MICRO:,.2f}".replace(",", " ").replace(".", ",")


def percent(value):
    ratio = Fraction(value) * 100
    return f"{Decimal(ratio.numerator) / Decimal(ratio.denominator):.3f}".replace(".", ",")


def describe_case(case):
    date = case["first_block_date"]
    stop = f"Первое препятствие {date} - {reason_code(case)}" if date else "Проверки пройдены до конца года"
    if case["status"] == "UNKNOWN":
        outcome = "общих переходов нет, сравнение UNKNOWN"
    else:
        outcome = f"общий отрезок до {case['through']} включает {case['transitions']} переходов"
    return f"В {case['year']} году при {case['bp']} б.п. {outcome}. {stop}"


def february_example(feb):
    if feb["through"] != "2019-02-27" or reason_code(feb) != "B/CASH/FAIL":
        return describe_case(feb)
    feb_books = feb["books"]
    historical = feb_books["H"]["full_base"]["nav_micro"] - feb_books["M"]["full_base"]["nav_micro"]
    original = feb_books["M"]["base"]["nav_micro"] - feb_books["H"]["base"]["nav_micro"]
    with_cost = feb_books["M"]["adjusted"]["nav_micro"] - feb_books["H"]["adjusted"]["nav_micro"]
    table = "\n".join(
        f"| {model} | {usd(book['base']['nav_micro'])} | {usd(book['adjusted']['nav_micro'])} | "
        f"{percent(book['base']['drawdown'])}% | {percent(book['adjusted']['drawdown'])}% | "
        f"{book['adjusted']['peak']} / {book['adjusted']['trough']} |"
        for model, book in feb_books.items()
    )
    return f"""При 25 б.п. в 2019 году первое препятствие возникает на сигнале B {feb['first_block_date']}, запас кассы отрицателен на {usd(-feb['reasons'][0]['slack_micro'])} USD. До {feb['through']} остаются {feb['transitions']} переходов. За полный архивный год H опережал M на {usd(historical)} USD. На общем коротком отрезке уже M опережает H на {usd(original)} USD по исходным оценкам и на {usd(with_cost)} USD после поправки. Смена первого места относительно полного года в этом сравнении возникает при выборе даты окончания

| Книга | Исходный NAV, USD | NAV с поправкой, USD | Исходная просадка | Просадка с поправкой | Пик / дно после поправки |
| --- | ---: | ---: | ---: | ---: | --- |
{table}"""


def drawdown_example(comparison, january):
    if (comparison["through"], january["through"]) != ("2020-04-29", "2020-01-30"):
        return "\n\n".join(describe_case(case) for case in (comparison, january))
    h10 = comparison["books"]["H"]
    h50 = january["books"]["H"]
    h10_cost = h10["base"]["nav_micro"] - h10["adjusted"]["nav_micro"]
    h50_cost = h50["base"]["nav_micro"] - h50["adjusted"]["nav_micro"]
    b10_cost = (comparison["books"]["B"]["base"]["nav_micro"] - comparison["books"]["B"]["adjusted"]["nav_micro"])
    b10_window = (comparison["books"]["B"]["full_base"]["nav_micro"] - comparison["books"]["B"]["base"]["nav_micro"])
    attribution = ""
    if any(reason["status"] == "UNKNOWN" for reason in comparison["reasons"]):
        attribution = describe_case(comparison) + "\n\n"
    return attribution + f"""В 2020 году у B на 10 б.п. исходный NAV на {comparison['through']} ниже исходного NAV конца года на {usd(b10_window)} USD. Поправка на тех же датах дополнительно уменьшает NAV на {usd(b10_cost)} USD. Просадка H при 10 б.п. достигает {percent(h10['adjusted']['drawdown'])}% с дном {h10['adjusted']['trough']}. При 50 б.п. наблюдение обрывается {january['through']}, просадка H равна {percent(h50['adjusted']['drawdown'])}%. Мартовское дно выпадает из наблюдения, хотя расход H на оставшемся отрезке увеличивается с {usd(h10_cost)} до {usd(h50_cost)} USD"""


def section(cases, domains, counts):
    feb = cases["2019"][25]
    comparison = cases["2020"][10]
    january = cases["2020"][50]
    empty = cases["2021"][200]
    range_rows = "\n".join(
        f"| {year} | {domains[year]['last_bp'] or domains[year]['status']} | {cases[year][10]['through'] or 'н/д'} | "
        f"{cases[year][10]['transitions']} из {cases[year][10]['total_transitions']} |"
        for year in YEARS
    )
    empty_example = describe_case(empty)
    if empty["status"] == "UNKNOWN" and reason_code(empty) == "H/LIMIT/FAIL|M/LIMIT/FAIL":
        empty_example = f"При 200 б.п. в 2021 году ограничения цен H и M срабатывают на первом исполнении {empty['first_block_date']}, сравнение UNKNOWN"
    leader_result = (f"Во всех {counts['nonempty']} непустых случаях ценовая поправка сохранила первого на тех же датах"
                     if not counts["changed_leaders"]
                     else f"Ценовая поправка сменила первого на тех же датах в {counts['changed_leaders']} случаях")
    last_complete = [cases[year][0]["record_coverage"]["through"] for year in ("2019", "2020")]
    if all(last_complete):
        coverage = f"При требовании полноты всех подач наблюдение ограничивается датой {last_complete[0]} в 2019 году и {last_complete[1]} в 2020 году"
    else:
        coverage = "При требовании полноты всех подач отсутствие общего закрытия дает UNKNOWN"
    return f"""### Просадка и лидер на общем отрезке до первого ограничения

Архив содержит три отдельные книги H, B и M для каждого старта США в 2019, 2020 и 2021 годах. Начальная оценка каждой книги равна 100 000 USD. При ставке $b$ б.п. для исполнения с ценой $C$ в центах и подписанным количеством $q$ рассчитывается расход $|q|\\lceil Cb/10000\\rceil (10000+3\\,\\mathrm{{sign}}(q))$ в микро-USD. Поправка включает изменение комиссии. Из архивного NAV на дату $t$ вычитается сумма расходов по записанным исполнениям до $t$ включительно

Общая граница ставится на последнем закрытии строго раньше первого FAIL или UNKNOWN любой из трех книг. Касса проверяется на сигнале, цена на исполнении. Все причины на первой дате сохраняются. Логарифмический рост равен $10000\\log(V_t/V_0)$ в б.п. Просадка равна максимуму $1-V_t/\\max_{{s\\le t}}V_s$ с учетом начальной оценки. При равной глубине сохраняются раннее дно и затем ранний пик. Тот же расчет повторяется на исходном NAV на совпадающих датах, логарифмический рост остается за наблюденный период

В {counts['nonempty']} из 24 сочетаний года и ставки есть общий переход. В {counts['full']} сочетаниях сохранен весь год, в {counts['shortened']} остается непустая часть года. {leader_result}. Границы полного года ниже 10 б.п. по подготовленной штабом области двух проверок

| Год | Верхняя граница полной области, б.п. | Последнее закрытие при 10 б.п. | Переходы |
| --- | ---: | --- | ---: |
{range_rows}

{february_example(feb)}

{drawdown_example(comparison, january)}

{empty_example}. В архиве 2019 года остается 2 подачи без собственного наблюдения исполнения, в архиве 2020 года их 23. {coverage}. Основные таблицы условны по записанным исполнениям. Позднейшие расходы исключены, измененный годовой счет и рыночное исполнение остаются UNKNOWN

[Общие отрезки](prefix.csv), [разность горизонта и издержек](effects.csv), [автономное приложение](demo.html)
"""


def make_demo(data, cases, domains):
    archive = {}
    conditions = {}
    for year in YEARS:
        dates = tape(data, year, MODELS[0])
        archive[year] = dict(dates=dates, nav={model: [int(data.days[(year, model, date)]["nav_micro"])
                                                     for date in dates] for model in MODELS},
                             domain=domains[year])
        conditions[year] = cases[year]
    payload = dict(years=YEARS, rates=RATES, models=MODELS, start_nav=START_NAV, archive=archive, cases=conditions)
    raw = json_text(payload).replace("<", "\\u003c")
    layout = (HERE / "demo_template.html").read_text(encoding="utf-8")
    script = (HERE / "demo.js").read_text(encoding="utf-8")
    return layout.replace("{{DATA}}", raw).replace("{{SCRIPT}}", script)


def run(root, output):
    shared = root / "research/hq_reviews/r98/shared"
    data = read_archive(shared)
    cases = {year: {bp: analyze(data, year, bp) for bp in RATES} for year in YEARS}
    domains = {year: common_domain(data, year) for year in YEARS}
    all_cases = [case for rates in cases.values() for case in rates.values()]
    nonempty = [case for case in all_cases if case["status"] == "OK"]
    full = [case for case in nonempty if case["transitions"] == case["total_transitions"]]
    counts = dict(cases=len(all_cases), nonempty=len(nonempty), full=len(full), shortened=len(nonempty)-len(full),
                  empty=len(all_cases)-len(nonempty),
                  changed_leaders=sum(case["leaders"]["base"] != case["leaders"]["adjusted"] for case in nonempty))
    for case in full:
        domain = domains[case["year"]]
        if domain["last_bp"] is not None and case["bp"] > Fraction(domain["last_bp"]):
            raise ValueError(f"{case['year']}/{case['bp']} - полный отрезок выходит за область штаба")
    summary = dict(
        base_sha=BASE, role="sol_2", scope="RECORDED_EXECUTIONS", counts=counts, domains=domains,
        cases=[compact(case) for case in all_cases],
        signal_cash_differences=[dict(year=year, model=model, signal=row["signal"],
                                      difference_micro=int(row["cash_micro"])-int(row["day_cash_micro"]))
                                 for (year, model, _), row in data.packets.items()
                                 if row["cash_micro"] != row["day_cash_micro"]],
        market={"status": "STOP", "reason": "Допущен только статический расчет"},
        changed_positions={"status": "UNKNOWN", "reason": "Условия относятся к сохраненным количествам"},
    )
    output.mkdir(parents=True)
    write_csv(output / "prefix.csv", [prefix_row(case, model) for case in all_cases for model in MODELS])
    write_csv(output / "effects.csv", [effects_row(case, model) for case in all_cases for model in MODELS])
    (output / "summary.json").write_text(json_text(summary, pretty=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(cases, domains, counts), encoding="utf-8")
    (output / "demo.html").write_text(make_demo(data, cases, domains), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование - run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
