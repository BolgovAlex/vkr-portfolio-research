"""Воспроизводит учебные свидетельства R84 Sol 4"""

import argparse
import csv
import hashlib
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import summarize
from probes import HIGH, LOW, check, fixed_path, load_module, tick_witnesses


BASE_SHA = "81b694dcf6d45e695d8aee833869f148d0c20b93"
MANIFEST_SHA = "8ec21b3931ce37b2cfab23371022a22b0c5af0a8fb4c161b4a18a5112e406f40"
HQ = Path("research/hq_reviews")
YEARS = ("2019", "2021")
VARIANTS = {"constant_close": "OK", "reversed_limits": "OK", "missing_close": "UNKNOWN", "oversell": "STOP",
            "no_orders": "OK", "existing_refusals_only": "OK", "required_exit_refused": "OK"}


def verify_inputs(root):
    manifest = (root / HQ / "r84/sol_4.sha256").read_bytes()
    check(hashlib.sha256(manifest).hexdigest() == MANIFEST_SHA, "Изменилась закрепленная опись Sol 4")
    for line in manifest.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        check(hashlib.sha256((root / relative).read_bytes()).hexdigest() == digest, f"Изменился вход {relative}")


def read_calendar(root):
    with (root / HQ / "r82/shared/calendar.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def money(micro, places=6):
    return f"{Decimal(micro) / 1_000_000:.{places}f}".replace(".", ",")


def number(exact, places=6):
    value = Fraction(exact)
    return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}".replace(".", ",")


def write_section(output, reports, orders):
    replay = reports["2019"]["reversed_limits"]
    stress = replay["loss_before_first_refusal"]
    other = reports["2021"]["reversed_limits"]
    check((replay["first_refusal"]["any"]["bp"], stress["total_loss_micro"]) ==
          (other["first_refusal"]["any"]["bp"], other["loss_before_first_refusal"]["total_loss_micro"]),
          "Результаты двух календарей по ценам должны совпасть")
    close_events = [row for row in orders if row["year"] == "2019" and row["case"] == "reversed_limits" and row["filled"]]
    lines = []
    for side, label in (("buy", "Покупка"), ("sell", "Продажа")):
        for code in (LOW, HIGH):
            row = next(item for item in close_events if item["side"] == side and item["security_id"] == code)
            lines.append(f"| {label} | {number(Fraction(row['close_cents'], 100), 2)} | {row['margin_cents']} "
                         f"| {number(row['unrounded_headroom_bp'], 2)} | {number(row['first_refusal_bp'], 2)} "
                         f"| {row['limit_cents']} / {row['first_refused_price_cents']} |")
    limits = "\n".join(lines)
    def currency_parts(side):
        part = stress["sides"][side]
        return " | ".join(money(part[key]) for key in ("price_loss_micro", "fee_change_micro", "total_loss_micro"))

    section = f"""# Ценовой порог отказа и стоимость ухудшения до него

Сверка использует заявки, условный Close и подтвержденный ответ `close` каждого дня одной книги. Для исполненного количества q валовой номинал равен |q| × C / 100 USD, где C задан в центах. Комиссия составляет 3 б.п. от этого номинала. При известной цене за лимитом исполненное количество и комиссия нулевые. В учебной пробе отдельная покупка 20 акций уже отклонена при Close 10 USD и лимите 9,99 USD. Ее номинал по Close составляет 200 USD, превышение лимита - 10 б.п. от этой цены. У пропавшей необходимой цены исход исполнения `UNKNOWN`

Пусть h - запас до лимита в центах, то есть L − C для покупки и C − L для продажи. При общем неблагоприятном смещении b б.п. цена меняется на floor(C × b / 10 000) центов. Условие исполнения эквивалентно смещению не более h центов. Поэтому при h ≥ 0 первый отказ наступает при b* = 10 000 × (h + 1) / C. Граница непрерывной проверки без округления равна 10 000 × h / C, включительно. У целочисленного правила интервал допустимых b заканчивается перед b*. Для продажи рассматриваются положительные цены

| Сторона | Close, USD | Запас, центы | Запас без округления, б.п. | Первый отказ, б.п. | Последний проход / первый отказ, центы |
|---|---:|---:|---:|---:|---:|
{limits}

На Close 40 USD запас в центах больше, а значение в б.п. меньше, чем на Close 10 USD. Следовательно, ранжирование по центам может дать обратный порядок даже для заявок одной стороны. В проверке двух календарей покупка и продажа по 40 USD первыми отказывают при 12,5 б.п. При 11,25 б.п. точный сдвиг для 40 USD составляет 4,5 цента, после округления обе заявки сохраняются на четырех центах. На первом общем пороге сдвиги равны одному и пяти центам соответственно для цен 10 и 40 USD. Обязательный выход по 10 USD впервые отказывает при 30 б.п. в отдельной пробе его лимита. Заявка на обязательный выход проверена 01.02 обоих лет. В пробе с уже нарушенным лимитом 40 акций сохраняются до следующего подтвержденного закрытия

Если B - первый общий порог по всем исходно исполненным заявкам, непосредственно перед ним сдвиг по каждой цене равен ceil(C × B / 10 000) − 1 центов. Последняя ступень в этом примере достигается уже при {number(stress['attaining_shift_bp'], 0)} б.п. На ней цены меняются на один и четыре цента, все четыре исходно исполненные заявки сохраняют количества. Для сделки с |q| акций и сдвигом k центов потеря по цене равна 10 000 × |q| × k микро-USD. Комиссия меняется на +3 × |q| × k микро-USD для покупки и на −3 × |q| × k для продажи. Суммы сверены повторным вызовом `close` с тем же входящим состоянием

| Сторона | Потеря по цене, USD | Изменение комиссии, USD | Совокупная потеря, USD |
|---|---:|---:|---:|
| Покупки | {currency_parts('buy')} |
| Продажи | {currency_parts('sell')} |

Совокупная потеря {money(stress['total_loss_micro'], 5)} USD составляет {number(stress['total_loss_bp_of_initial_nav'], 6)} б.п. от начального NAV 100 000 USD. Номинал и комиссия при исходных исполнениях составили {money(replay['gross_micro'], 2)} и {money(replay['fees_micro'], 2)} USD. При сохранении цены покупки в лимите оплата фиксированного количества вместе с комиссией укладывается в исходный резерв. Покрытие резерва проверяется по кассе сигнала за вычетом выплат на том же закрытии. Дальнейшая касса зависит от сроков поступления денег и собственного состояния следующего периода. В расчете фиксированы исходные количества и оценка остатков

Проверка проведена на двух учебных префиксах 2019 и 2021 с фиксированными заявками. Пробел по цене обязательной продажи оставляет последнее подтвержденное закрытие 31.01.2019 или 29.01.2021. Противоречащая остатку заявка дает `STOP` на тех же границах. Фактическое проскальзывание, глубина стакана и доходность политик остаются `UNKNOWN`. Рыночный допуск `NOT_GRANTED`
"""
    (output / "section.md").write_text(section, encoding="utf-8")


def run(root, output):
    verify_inputs(root)
    output.mkdir(parents=True, exist_ok=False)
    paths = root / HQ
    kit = load_module("r84_sol4_kit", paths / "r84/kit.py")
    process = load_module("r83_sol4_probe_close", paths / "r83/results/sol_4/adapter.py").process
    calendar = read_calendar(root)
    reports, witnesses, cases, orders, loss, cash = {}, [], [], [], [], []
    for year in YEARS:
        date_rows = [row for row in calendar if row["year"] == year]
        case = json.loads((paths / f"r84/shared/control_{year}.json").read_bytes())
        reports[year] = {}
        for variant, expected in VARIANTS.items():
            path, requests = fixed_path(case, date_rows, process, variant)
            analysis = summarize(path)
            check(analysis["status"] == expected and "transitions" in analysis, f"{year}/{variant}: {analysis['issues']}")
            first = analysis["first_refusal"]
            stress = analysis["loss_before_first_refusal"]
            cases.append({"year": year, "case": variant, "status": analysis["status"], "transitions": analysis["transitions"],
                          "last_confirmed": analysis["last_confirmed"], "stop_date": analysis.get("stop_date"),
                          "stop_op": analysis.get("stop_op"), "issue_key": ";".join(row["key"] for row in analysis["issues"]),
                          "reason": ";".join(row["reason"] for row in analysis["issues"]), "first_status": first["any"]["status"],
                          "first_bp": first["any"]["bp"], "existing_refusals": len(analysis["already_refused_keys"]),
                          "gross_micro": analysis["gross_micro"], "fees_micro": analysis["fees_micro"]})
            orders.extend({"case": variant, **row} for row in analysis["orders"])
            if stress is not None:
                loss.extend({"case": variant, **row} for row in stress["orders"])
                for row in stress["buy_reserve_by_date"]:
                    day = next(item for item in analysis["days"] if item["date"] == row["date"])
                    cash.append({"year": year, "case": variant, **row, "prior_cash_micro": day["prior_cash_micro"],
                                 "paid_at_close_micro": day["paid_at_close_micro"], "decision_cash_micro": day["decision_cash_micro"],
                                 "buys_at_limit_micro": day["buys_at_limit_micro"], "baseline_buy_outlay_micro": day["baseline_buy_outlay_micro"]})
            if variant in ("constant_close", "reversed_limits"):
                witnesses.extend({"case": variant, **row} for row in tick_witnesses(analysis, requests, process))
            reports[year][variant] = {key: value for key, value in analysis.items() if key not in ("days", "orders")}
            reports[year][variant]["synthetic_path_sha256"] = kit.digest(path)
    for filename, rows in (("cases.csv", cases), ("orders.csv", orders), ("ticks.csv", witnesses), ("loss.csv", loss), ("cash.csv", cash)):
        write_csv(output / filename, rows)
    document = {"base_sha": BASE_SHA, "manifest_sha256": MANIFEST_SHA, "role": "sol_4", "market_admission": "NOT_GRANTED",
                "scope": "R84_SYNTHETIC_PROBES", "starts": reports}
    (output / "summary.json").write_text(json.dumps(document, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                                         encoding="utf-8")
    write_section(output, reports, orders)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
