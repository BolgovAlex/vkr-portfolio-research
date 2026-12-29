"""Учебные календарные пробы Сол 3 и воспроизводимый раздел R92."""

from copy import deepcopy
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import AuditError, MICRO, OUTSIDE, UNKNOWN, _require, summarize
from fixture import SID, example
from isolated import event_examples, load_adapter, rank_events


BASE = "45da48ac303cf52d4e5d027746779ead123d7046"
R92 = Path("research/hq_reviews/r92")
CALENDAR = Path("research/hq_reviews/r82/shared/calendar.csv")
YEARS = ("2019", "2021")


def input_versions(root):
    manifest = R92 / "sol_3.sha256"
    files = {}
    _require((root / manifest).is_file(), str(manifest), "MISSING_MANIFEST")
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        terms = line.split(maxsplit=1)
        _require(len(terms) == 2, str(manifest), "INVALID_MANIFEST_LINE")
        digest, name = terms
        path = root / name
        _require(name not in files and path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                 name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    needed = [CALENDAR, *(R92 / "shared" / f"control_{year}.json" for year in YEARS)]
    _require(all(p.as_posix() in files for p in needed), str(manifest), "REQUIRED_INPUT_OUTSIDE_MANIFEST")
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def load_inputs(root):
    with (root / CALENDAR).open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    filters = {year: [r for r in rows if r["year"] == year] for year in YEARS}
    cases = {year: json.loads((root / R92 / "shared" / f"control_{year}.json").read_text(encoding="utf-8"))
             for year in YEARS}
    _require(all(cases[y]["year"] == y for y in YEARS), "control", "WRONG_CASE_YEAR")
    return cases, filters, load_adapter(root)


def _delay_limits(rows, field):
    values = [r[field] for r in rows if r[field] is not None]
    return {"known": len(values), "min": min(values) if values else None, "max": max(values) if values else None}


def _audit_practice(cases, calendars, adapter):
    reports, practice_days, price_checks = [], [], []
    for year in YEARS:
        path = example(cases[year], calendars[year], adapter)
        blocked_trade = example(cases[year], calendars[year], adapter, unfilled=True)
        wrong_mark = deepcopy(path)
        # После сделки цена закрытия подменена без изменения исходной цены в наблюдении
        wrong_mark["days"][1]["close"]["prices_cents"][SID] += 1
        missing_mark = deepcopy(path)
        del missing_mark["days"][1]["observation"]["prices_cents"][SID]
        for label, probe in (
            ("SOLD_THEN_PAID", path), ("MANDATORY_SALE_UNFILLED", blocked_trade),
            ("STOP_ON_CHANGED_MARK", wrong_mark), ("UNKNOWN_ON_MISSING_MARK", missing_mark),
        ):
            report = summarize(probe)
            reports.append({"case": label, "year": year, "report": report})
            for row in report.get("days", []):
                practice_days.append({"year": year, "case": label, **row})
            for row in report.get("valuation", []):
                price_checks.append({"case": label, **row})
    return reports, practice_days, price_checks


def make_summary(rows, cases, refusals, practice):
    rankings = rank_events(rows)
    timers = {}
    for year in YEARS:
        filtered = [r for r in rows if r["year"] == year]
        timers[year] = {
            "events": len(filtered), "event_dates": len({r["date"] for r in filtered}),
            "simultaneous_event_dates": len({r["date"] for r in filtered if r["date_events"] > 1}),
            "zero_rate_events": sum(r["rate_micro_per_share"] == 0 for r in filtered),
            "held_r83_ok": sum(r["held_adapter_status"] == "OK" for r in filtered),
            "buy_r83_ok": sum(r["buy_adapter_status"] == "OK" for r in filtered),
            "same_close_model_pay": sum(r["model_pay_close"] == r["date"] for r in filtered),
            "pay_outside": sum(r["model_pay_close"] == OUTSIDE for r in filtered),
            "available_outside": sum(r["model_available_open"] == OUTSIDE for r in filtered),
            "timing": {f: _delay_limits(filtered, f) for f in (
                "origin_to_pay_calendar_days", "origin_to_pay_sessions", "pay_to_available_calendar_days",
                "pay_to_available_sessions", "origin_to_available_calendar_days", "origin_to_available_sessions",
            )},
        }
    flags = [{"year": p["year"], "case": p["case"], "status": p["report"]["status"],
              "confirmed_days": p["report"].get("confirmed_days", 0), "issues": p["report"]["issues"]}
             for p in practice]
    success = next(p["report"] for p in practice if p["year"] == "2021" and p["case"] == "SOLD_THEN_PAID")
    evidence = {p["date"]: p for p in success["days"]}
    return {
        "status": "OK", "base_commit": BASE, "scope": "SYNTHETIC_ISOLATED_ONLY",
        "event_examples": len(rows), "post_basis_variants": len(cases),
        "rankings_within_year": rankings, "calendar_summary": timers,
        "r83_boundary_refusals": refusals, "practice_statuses": flags,
        "example_2021": {
            "sale_and_earning": evidence["2021-01-05"], "pay_without_trade": evidence["2021-01-06"],
            "sale_cash_release": evidence["2021-01-08"], "claim": success["claims"][0],
        },
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN, "actual_spendability": UNKNOWN,
        "combined_annual_results": UNKNOWN,
    }


def _decimal(value, places):
    with localcontext() as ctx:
        v = Fraction(value)
        ctx.prec = max(50, len(str(abs(v.numerator))) + places + 2)
        return f"{Decimal(v.numerator) / Decimal(v.denominator):.{places}f}"


def _usd(value):
    return _decimal(Fraction(value, MICRO), 6).rstrip("0").rstrip(".") or "0"


def _human(value, places=6):
    return _decimal(value, places).replace(".", ",")


def _money(value):
    return _usd(value).replace(".", ",")


def section(report):
    ranks = report["rankings_within_year"]
    a, b = ranks[0]["first_dollar_tie_split"]
    x = report["example_2021"]
    sale, pay, release = x["sale_and_earning"], x["pay_without_trade"], x["sale_cash_release"]
    limits = report["calendar_summary"]
    maximum_bp = max(g["max_bp"] for result in ranks for g in result["amount_groups"])
    lines = [
        "## Право на дивиденд возникает на входящем количестве",
        "",
        f"Две вымышленные сетки США за 2019 и 2021 годы, ревизия `{report['base_commit']}`. "
        "На каждой дате права проверяем 100 входящих акций соответствующего учебного выпуска и "
        "передаем R83 весь набор событий даты. Отдельно проверяем продажу 100 акций на закрытии и "
        "покупку 100 с нуля на этом же закрытии. При ставке d USD и количестве до сделки q "
        "начисление равно q × d. Ошибка при использовании конечного количества равна "
        "(количество после сделки минус q) × d. Продажа сохраняет право, покупка с нуля дает ноль. "
        "[Все события и сроки](event_rights.csv) и [два варианта на каждый ключ](post_basis.csv)",
        "",
        "| Учебный старт | Событий | Нулевых ставок | С выплатой на том же закрытии | Выплата вне горизонта |",
        "|---|---:|---:|---:|---:|",
    ]
    for year in YEARS:
        r = limits[year]
        lines.append(f"| {year} | {r['events']} | {r['zero_rate_events']} | {r['same_close_model_pay']} "
                     f"| {r['pay_outside']} |")
    lines += [
        "",
        "На первых сессиях 02.01.2019 и 04.01.2021 R83 возвращает STOP для гипотетического входа "
        "со 100 акциями, поскольку модель начинает с пустой позиции. Для этих двух нулевых ставок "
        "сумма по формуле равна нулю. Проба покупки с нуля проходит. На остальных 68 ключах "
        "R83 подтверждает право при удержании 100 акций, в том числе нулевые суммы со своим ключом. "
        "[Отказы R83](adapter_refusals.json)",
        "",
        "У ошибки продажи знак минус, у ошибки покупки плюс. Ее модуль равен 0, 12,50 или 25 USD. "
        "В базисных пунктах делим его на стоимость 100 акций по закрытию даты права и умножаем на 10 000. "
        f"На {a['date']} у {a['security_id']} и на {b['date']} у {b['security_id']} сумма одинакова, "
        f"{_money(a['right_100_micro'])} USD. Стоимость 100 акций равна "
        f"{_money(a['value_100_micro'])} и {_money(b['value_100_micro'])} USD, "
        f"поэтому относительная ошибка различается, {_human(a['right_100_bp'])} и "
        f"{_human(b['right_100_bp'])} б.п. Это первый по датам пример равной суммы с разной ошибкой в б.п. в 2019 году",
        "",
        f"В 2019 году таких ничьих {ranks[0]['dollar_ties_split_by_bp']}, "
        f"в 2021 году {ranks[1]['dollar_ties_split_by_bp']}. На каждом календаре проверены "
        f"{ranks[0]['pairs']} пар событий. Строгих разворотов между разными суммами нет. "
        "Группы 0, 12,50 и 25 USD имеют непересекающиеся диапазоны в б.п. "
        f"Наибольший модуль относительной ошибки равен {_human(maximum_bp)} б.п. в обоих календарях. "
        "[Границы групп и примеры](rankings.json)",
        "",
        "PLAN_CLOSE переносит право в кассу на первом закрытии не раньше плановой даты. "
        "Следующее торговое открытие отделяет этот платеж от доступной кассы. Для 34 ключей "
        "в каждом году, у которых видны оба срока, от возникновения права до закрытия выплаты "
        "проходит от 0 до 7 календарных дней. До следующего открытия проходит еще одна сессия, "
        f"по календарю от 1 до {limits['2019']['timing']['pay_to_available_calendar_days']['max']} дней в 2019-м "
        f"и до {limits['2021']['timing']['pay_to_available_calendar_days']['max']} в 2021-м. Максимум от права "
        f"до открытия составляет {limits['2021']['timing']['origin_to_available_calendar_days']['max']} "
        "календарных дней в обоих стартах. Для события 31 декабря каждого года "
        "выплата и доступность OUTSIDE, последнее наблюдение 31 декабря. "
        "[Даты и лаги](event_rights.csv)",
        "",
        "В отдельной пятисессионной пробе 05.01.2021 продаются все 100 акций. "
        f"Входящая позиция дает {_money(sale['price_change_micro'])} USD переоценки и "
        f"{_money(sale['earned_micro'])} USD нового права. Комиссия "
        f"{_money(sale['fees_micro'])} USD, прирост NAV {_money(sale['nav_change_micro'])} USD. "
        f"На закрытии 06.01 при отсутствии сделок право погашается на {_money(pay['paid_micro'])} USD. "
        "NAV меняется на 0 USD, поскольку право превращается в кассу. Повторный доход завысил бы "
        f"NAV на {_money(pay['double_income_nav_error_micro'])} USD. Включение выплаты в доступную кассу "
        f"той же сессии завысило бы ее на те же {_money(pay['premature_cash_error_micro'])} USD "
        f"при нулевой ошибке NAV. До выплаты расчетная касса {_money(pay['cash_before_payment_micro'])} USD, "
        f"после закрытия {_money(pay['closing_cash_micro'])} USD. Условный порог 99 100 USD проходит "
        "только при зачете платежа раньше открытия 07.01. Это проверка двух отметок кассы без заявки. "
        f"Отдельно 08.01 выходит из расчетов продажа на {_money(release['released_sales_micro'])} USD "
        "без нового дохода. [Дневные проводки](practice_days.csv)",
        "",
        "Эти величины характеризуют арифметику на вымышленных количествах и ценах. "
        "Реальные ставки, фактическое перечисление и расходуемость остаются UNKNOWN. "
        "Совместный итог шести учебных счетов собирает штаб",
    ]
    return "\n".join(lines) + "\n"


def _presentation(row):
    output = {}
    for name, value in row.items():
        if "_bp" in name and isinstance(value, str) and value not in (OUTSIDE, UNKNOWN):
            value = Fraction(value)
        if isinstance(value, Fraction):
            output[name + "_exact"] = str(value)
            output[name] = _decimal(value, 12)
        else:
            output[name] = value
        if name.endswith("_micro") and (value is None or type(value) is int):
            output[name.removesuffix("_micro") + "_usd"] = _usd(value) if value is not None else None
    return output


def _write_csv(target, name, rows):
    layout = list(dict.fromkeys(k for row in rows for k in _presentation(row)))
    with (target / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=layout, lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(_presentation, rows))


def _write_json(target, name, value):
    (target / name).write_text(json.dumps(value, default=str, ensure_ascii=False, sort_keys=True,
                                         allow_nan=False, indent=2) + "\n", encoding="utf-8")


def run(root, target):
    versions = input_versions(root)
    cases, calendars, adapter = load_inputs(root)
    rows, probes, refusals = [], [], []
    for year in YEARS:
        try:
            src, variants, rejected = event_examples(cases[year], calendars[year], adapter)
        except adapter.ContractError as error:
            raise AuditError(error.status, error.issue["key"], error.issue["reason"]) from None
        rows.extend(src)
        probes.extend(variants)
        refusals.extend(rejected)
    practice, practice_days, valuation = _audit_practice(cases, calendars, adapter)
    report = make_summary(rows, probes, refusals, practice)
    text = section(report)
    target.mkdir()
    for name, table in (("event_rights.csv", rows), ("post_basis.csv", probes), ("practice_days.csv", practice_days),
                        ("practice_valuation.csv", valuation)):
        _write_csv(target, name, table)
    _write_json(target, "input_versions.json", versions)
    _write_json(target, "rankings.json", report["rankings_within_year"])
    _write_json(target, "adapter_refusals.json", refusals)
    _write_json(target, "practice_reports.json", practice)
    _write_json(target, "summary.json", report)
    (target / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    root, target = map(Path, sys.argv[1:])
    try:
        run(root, target)
    except AuditError as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": exc.status, "base_commit": BASE, "issues": [exc.issue]})
        raise SystemExit(str(exc)) from None
