"""Детерминированная денежная сверка R90 и режим до закрытия"""

import argparse
from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ledger import KEY, Balance, Book, Holding, Refusal, compare_pair, iso, need
from study import ACCOUNT_FIELDS, PAIR_FIELDS, SOURCE, YEARS, make_holdings, study


AUTHOR_TESTS = 13
TABLE_KEYS = {
    "accounts": ACCOUNT_FIELDS,
    "pairs": PAIR_FIELDS,
    "daily_movements": (*KEY, "model", "date", "previous_date"),
    "selection": ("scope", "pair", "sample"),
    "omitted": (*KEY, "pair", "scope", "sample"),
    "unknowns": (*KEY, "security_id", "status", "first_problem", "q_H", "q_B", "q_M"),
}


def display(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, ".12f")
    if value is not None:
        return value
    return ""


def write_csv(path, rows, first=()):
    fields = (*first, *(name for name in rows[0] if name not in first)) if rows else first
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: display(value) for name, value in row.items()})


def probes():
    report = []
    bad = dict(year="2019", model="B", date="2019-01-03", nav_usd="11", position_count="1",
               marked_positions_usd="10", settled_cash_usd="0", unsettled_sales_usd="0",
               dividend_receivables_usd="0")
    for case, action in (
        ("BALANCE_CONFLICT", lambda: Balance.from_row(bad)),
        ("MISSING_POSITION_ROW", lambda: make_holdings([], ("2019", "1", "2018-12-31", "2019-01-02", "2019-02-01"))),
    ):
        try:
            action()
        except Refusal as error:
            report.append(dict(case=case, status=error.status, key=error.issue["key"],
                               reason=error.issue["reason"], residual=None))
        else:
            raise AssertionError(f"Проба {case} принята")
    a = Book(Fraction(200), Fraction(204), Fraction(2), 1, 1)
    b = Book(Fraction(100), Fraction(103), Fraction(1), 1, 1)
    missing = Holding("SYN.FIRST", {"B": 8, "H": 4}, None, "UNKNOWN", "")
    canceled = compare_pair("B", "H", a, b, [missing])
    need(canceled["projected_diff"] == 0 and canceled["residual"] == Fraction("-0.01"),
         "probes", "Общий неизвестный коэффициент не сократился")
    report.append(dict(case="EQUAL_COEFFICIENT", status="OK", key=missing.security,
                       reason="Общее неизвестное сокращено точно", residual=canceled["residual"]))
    broken = Holding("SYN.FIRST", {"B": 8, "H": 3}, None, "UNKNOWN", "")
    unresolved = compare_pair("B", "H", a, b, [broken])
    need(unresolved["residual"] is None, "probes", "Ненулевой коэффициент должен сохранить неизвестность")
    report.append(dict(case="DIFFERENT_COEFFICIENT", status="UNKNOWN", key=broken.security,
                       reason="Различные коэффициенты неизвестного исхода", residual=None))
    return sorted(report, key=lambda row: row["case"])


def summarize(data, limits):
    accounts, pairs = data["accounts"], data["pairs"]
    resolved = [row for row in pairs if row["projection_status"] == "OK"]
    known = [row for row in accounts if row["projected_status"] == "OK"]
    unknown = data["unknowns"]
    signs_changed = []
    for row in data["selection"]:
        full, reduced = row["all_mean_log_bp"], row["mean_log_bp"]
        if row["sample"] != "ALL" and full is not None and reduced is not None and full * reduced < 0:
            signs_changed.append({name: row[name] for name in ("scope", "pair", "sample", "periods", "selected",
                                                              "all_mean_log_bp", "mean_log_bp")})
    return dict(
        scope="PREFIX" if limits else "FULL", through=limits, periods=len(pairs) // 3,
        archive_audit=data["audit"], interval_transitions=len(data["daily_movements"]),
        nav_accounts=len(accounts), account_projections=len(known),
        zero_account_residuals=sum(row["residual_usd"] == 0 for row in known),
        pair_projections=len(resolved),
        zero_pair_residuals=sum(row["residual"] == 0 for row in resolved),
        unknown_outcome_rows=len(unknown),
        pair_counts=dict(sorted(Counter(row["pair"] for row in resolved).items())),
        common_periods=sum(row["common_usable"] for row in pairs) // 3,
        all_account_periods=sum(row["all_accounts_known"] for row in pairs) // 3,
        selection=data["selection"], sign_changes=signs_changed,
        actual_cash_availability="UNKNOWN", causality="UNKNOWN", market_run="NOT_GRANTED",
        market_calls=0, optimizer_calls=0,
    )


def human(value, digits):
    if value is None:
        return "UNKNOWN"
    with localcontext() as context:
        context.prec = 70
        decimal = Decimal(value.numerator) / Decimal(value.denominator) if isinstance(value, Fraction) else value
        return format(decimal, f".{digits}f").replace(".", ",")


def section(data, summary):
    text = [
        "## Сверка прироста и влияние отбора периодов",
        "",
        f"В выборке {summary['periods']} полных интервалов от закрытия после одного пакета "
        "до закрытия после следующего. Это три отдельных старта США 2019, 2020 и 2021 годов. "
        f"Суммы сошлись на {summary['nav_accounts']} строках счета и на "
        f"{summary['interval_transitions']} соседних переходах внутри интервалов",
        "",
        "На каждом закрытии NAV равен сумме оценки акций, свободной кассы, выручки к расчету "
        "и дивидендных требований. Попарно компенсирующиеся чистые движения денежных статей "
        "дают ноль в их сумме. Дневные снимки позволяют сверить эту сумму и изменение NAV",
        "",
        r"Условный результат входящих акций равен $G_{USD}=\sum_i q_i E_i r_i$, где $E_i$ "
        "переведена в USD. Изменение NAV равно $G_{USD}-F+U$, где $F$ - комиссия только "
        "выходного пакета, $U$ - остаток. Для пары нормируем каждую книгу на ее собственный "
        "входящий NAV. Парный остаток равен разности простых приростов плюс разность комиссий "
        "минус разность условных проекций. Член с общим неизвестным исходом сокращается при точном "
        "равенстве $q_1/N_1=q_2/N_2$. При ненулевом коэффициенте проекция остается UNKNOWN, "
        "архивная разность NAV сохраняется",
        "",
        f"Условная проекция определена для {summary['account_projections']} из {summary['nav_accounts']} строк "
        f"счетов и для {summary['pair_projections']} из {len(data['pairs'])} парных строк. "
        "Остаток равен нулю "
        f"на {summary['zero_account_residuals']} определенных строках счета и "
        f"на {summary['zero_pair_residuals']} определенных парных строках. "
        f"Неизвестны {summary['unknown_outcome_rows']} одноакционных исходов",
        "",
    ]
    first = next((row for row in data["accounts"] if row["model"] == "H" and row["period"] == 1
                  and row["projected_status"] == "OK"), None)
    if first is not None:
        text.extend([
            f"На отрезке {first['start']} - {first['end']} NAV книги H изменился на "
            f"{human(first['change_usd'], 6)} USD. Проекция входящих акций дала "
            f"{human(first['projected_usd'], 6)} USD, выходная комиссия внесла "
            f"{human(first['fee_contribution_usd'], 6)} USD. Остаток равен "
            f"{human(first['residual_usd'], 6)} USD",
            "",
        ])
    transfer = next((row for row in data["daily_movements"] if row["delta_money_usd"] == 0
                     and row["money_offset_usd"] > 0 and row["delta_settled_cash_usd"] > 0
                     and row["delta_unsettled_sales_usd"] == -row["delta_settled_cash_usd"]), None)
    if transfer is not None:
        text.extend([
            f"На {transfer['date']} у {transfer['model']} касса выросла на "
            f"{human(transfer['delta_settled_cash_usd'], 6)} USD, выручка к расчету сократилась "
            f"на ту же сумму. Денежные статьи в сумме дали 0 USD, изменение NAV "
            f"составило {human(transfer['delta_nav_usd'], 6)} USD и совпало с движением оценки акций",
            "",
        ])
    incomplete = next((row for row in data["pairs"] if row["projection_status"] == "UNKNOWN"), None)
    if incomplete is not None:
        group = [row for row in data["pairs"] if (row["year"], row["period"]) == (incomplete["year"], incomplete["period"])]
        resolved = next((row for row in group if row["projection_status"] == "OK"), None)
        text.extend([
            f"На первом интервале с пропуском {incomplete['start']} - {incomplete['end']} для {incomplete['pair']} "
            f"нет проекции по {incomplete['unknown_security_ids']}. Прямая архивная логарифмическая "
            f"разность равна {human(incomplete['observed_log_bp'], 6)} б.п."
            + (f" Для {resolved['pair']} проекция определена, парный остаток равен "
               f"{human(resolved['residual'], 6)} в долях единицы"
               if resolved is not None else ""),
            "",
        ])
    text.extend([
        "### Как отбор периодов меняет разности",
        "",
        "Каждый период получает равный вес. Единица - 10 000 × логарифм отношения валовых "
        "доходностей двух книг. Общая сетка состоит из сроков, где определены все три парные проекции",
        "",
        "| Пара | Все периоды | Разрешимые для пары | Общая сетка трех | Среднее исключенных для пары |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    table = {(row["pair"], row["sample"]): row for row in data["selection"] if row["scope"] == "ALL"}
    for pair in ("B-H", "H-M", "B-M"):
        all_row, own, joint = (table[pair, sample] for sample in ("ALL", "PAIR", "COMMON"))
        values = [f"{human(row['mean_log_bp'], 6)} ({row['selected']})" for row in (all_row, own, joint)]
        values.append(f"{human(own['omitted_mean_log_bp'], 6)} ({own['omitted']})")
        text.append(f"| {pair} | " + " | ".join(values) + " |")
    text.extend([
        "",
        "Разность полного среднего и среднего на выбранной сетке равна доле исключенных "
        "сроков, умноженной на разницу между средними исключенных и выбранных сроков. "
        "Вклад отдельного пропущенного срока равен его отклонению от среднего выбранной "
        "сетки, деленному на число всех сроков",
        "",
    ])
    if summary["periods"] == 33:
        bh = table["B-H", "PAIR"]
        bm = table["B-M", "PAIR"]
        text.extend([
            f"Исключенные сроки снижают полное среднее B-H на {human(-bh['all_minus_selected_bp'], 6)} б.п. "
            f"и B-M на {human(-bm['all_minus_selected_bp'], 6)} б.п. относительно разрешимой сетки. "
            "Полные архивные разности обеих пар отрицательны. На выбранной и на общей сетках "
            "они положительны. В рукописи вывод о знаке архивного результата опирается на все "
            "33 срока, а вывод о составе ограничен разрешимой сеткой",
            "",
        ])
    text.append(
        "Проекция условна на ценах и правах R80 и входящих количествах. Денежные снимки "
        "определяют чистые изменения, фактическое движение отдельных выплат и причинный эффект "
        "предпочтений остаются UNKNOWN. "
        "[Архив закрытий](../../../../r70/archive/daily.csv), "
        "[счета периода](../../../shared/accounts.csv), [метод](../../../PLAN.md)"
    )
    return "\n".join(text) + "\n"


def limits_from(values):
    if not values:
        return {}
    if len(values) == 1 and "=" not in values[0]:
        iso(values[0], "through")
        return dict.fromkeys(YEARS, values[0])
    result = {}
    for value in values:
        year, sep, when = value.partition("=")
        need(sep and year in YEARS and year not in result, "through", "Граница должна быть DATE или уникальный YEAR=DATE")
        iso(when, "through")
        need(when[:4] == year or when == f"{int(year)-1}-12-31", "through", "Граница другого старта")
        result[year] = when
    return result


def reproduce(root, output, limits):
    data = study(root, limits)
    summary = summarize(data, limits)
    checks = probes()
    output.mkdir(parents=True, exist_ok=False)
    for name, fields in TABLE_KEYS.items():
        write_csv(output / f"{name}.csv", data[name], fields)
    write_csv(output / "checks.csv", checks)
    summary_file = dict(source_sha=SOURCE, source_input_hashes=data["input_hashes"],
                        full_hashes_checked=int(not limits), author_tests=AUTHOR_TESTS, **summary,
                        probes=checks)
    (output / "summary.json").write_text(json.dumps(summary_file, ensure_ascii=False, indent=2, allow_nan=False,
                                                     default=display) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(data, summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--through", action="append", default=[])
    args = parser.parse_args()
    try:
        reproduce(args.root.resolve(), args.out.resolve(), limits_from(args.through))
    except Refusal as error:
        print(json.dumps(dict(status=error.status, issues=[error.issue]), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from error
