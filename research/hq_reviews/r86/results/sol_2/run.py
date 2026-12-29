"""Детерминированная выдача Sol 2 из проекций R86"""

import csv
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from layer import KEY, PRICE_FIELDS, YEARS, Refusal, apply_row
from study import SOURCE, load_inputs, run_study, verify_inputs


def write_csv(path, rows, fields=None):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def author_probes(inputs, result):
    checks = []
    for year in YEARS:
        focus = next(row for row in result["focus"] if row["year"] == year and row["recovery"] == "UNKNOWN")
        key = tuple(focus[field] for field in (*KEY, "phase"))
        original, candidate = inputs.originals[key], inputs.recoveries[key]
        event_key = (*key[:4], "dividends")
        events = [inputs.events[event_key]]
        proof = inputs.recoveries[event_key]
        bad = dict(candidate, conditional_cents=candidate["candidate_cents"])
        cash_only = dict(bad, result="CASH_ONLY")
        attempts = (
            ("DIAGNOSTIC_AS_VALUATION", apply_row(None, "CLOSE", original, bad, events, proof)),
            ("FALSE_CASH_ONLY", apply_row(None, "CLOSE", original, cash_only, events, proof)),
            ("MISSING_QUEUE", apply_row(None, "CLOSE", original, events=events)),
            ("REPEATED_KEY", apply_row(key, "CLOSE", original, candidate, events, proof)),
        )
        for name, response in attempts:
            issue = response["issues"][0]
            checks.append(dict(zip(KEY, key[:4], strict=True)) | dict(
                phase=key[-1], probe=name, status=response["status"], key=issue["key"], reason=issue["reason"],
            ))
    return sorted(checks, key=lambda row: tuple(row[name] for name in (*KEY, "phase", "probe")))


def whole(value):
    return f"{value:,}".replace(",", " ")


def usd(cents):
    return format(Decimal(cents) / 100, ".2f").replace(".", ",")


def markdown(result):
    focus = result["focus"]
    witness = next(row for row in focus if row["security_id"] == "CUSIP.713448108" and row["date"] == "2021-12-02")
    diagnostic = next(row for row in result["gaps"]
                      if row["date"] == "2019-02-13" and row["security_id"] == "CUSIP.29364G103")
    counts = result["outcomes"]
    total = sum(counts.values())
    original_gaps = counts["UNKNOWN"] + counts["CASH_ONLY"]
    text = [
        "## Цена закрытия и дивидендное событие проверяются по разным условиям",
        "",
        f"На {whole(total)} ключах 2019 и 2021 годов исходная сетка содержала {original_gaps} пропуска. "
        f"Из опубликованной проекции приняты {counts['CASH_ONLY']} цен CASH_ONLY для условной оценки на закрытии. "
        f"Без цены для своей фазы осталось {counts['UNKNOWN']} ключей. "
        "Сигнальные отметки и цены для условного исполнения берутся из исходных таблиц своей фазы",
        "",
        "Условная цена оценки $V$ на ключе CLOSE равна исходному $P$, если $P$ был доступен. "
        "В остальных случаях $V$ получает значение $C$ только при подтвержденном CASH_ONLY, "
        "иначе значение неизвестно. Для $C$ нужны та же строка номинального закрытия, "
        "единичный множитель, отсутствие ошибки базы и единственный дивиденд с проверенной "
        "положительной ставкой и сроком вне разработки. Цена и ставка относятся к одной акции",
        "",
        "| Год | Перечень CLOSE | Ключей | Доступно до | Доступно после | Осталось пробелов |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    set_names = {"CUMULATIVE": "Накопительный", "ACTIVE": "Активные 16", "R85_UPPER": "Верхняя граница R85"}
    for row in result["coverage"]:
        if row["phase"] == "CLOSE":
            values = [whole(row[key]) for key in ("rows", "original_available", "phase_available", "new_gaps")]
            text.append(f"| {row['year']} | {set_names[row['set']]} | " + " | ".join(values) + " |")
    text.extend([
        "",
        "Единица знаменателя - сочетание года, сигнала, даты, выпуска и фазы. "
        "В MARK доступны 840 из 856 исходных отметок. Все 16 пропусков MARK лежат вне верхней "
        "границы R85. На CLOSE шесть из десяти возвращенных значений лежат вне этой границы. "
        "Оставшиеся четыре сокращают рабочий перечень возможных ценовых препятствий с 20 до 16",
        "",
        "### Когда цена или новое начисление могут понадобиться",
        "",
        "Пусть $q^-$ и $q^+$ - остатки до и после сделки. Для оценки остатка цена нужна при $q^+>0$. "
        "Новое начисление зависит от $q^->0$. На первой сессии смена знака остатка требует сделки "
        "по допустимому выпуску и цены для исполнения. Положительный входящий остаток выбывшего выпуска "
        "требует проверки обязательной продажи. При отказе он может сохраниться до последнего "
        "закрытия окна и заблокировать следующее решение",
        "",
        "| До и после | Что требуется на CLOSE | Допустимо среди 20 приоритетных ключей |",
        "| --- | --- | ---: |",
        "| 0 и 0 | Нет зависимости от оценки остатка и нового начисления | 20 |",
        "| 0 и положительный | Оценка остатка и исполнение покупки | 0 |",
        "| Положительный и 0 | Новое начисление и исполнение продажи | 0 |",
        "| Положительный и положительный | Оценка остатка и новое начисление | 20 |",
        "",
        "Все 20 приоритетных проблем возникли после первой сессии окна. "
        "В эти дни смена знака позиции за счет сделок исключена. Из 80 строк проверки 40 "
        "соответствуют допустимым знакам. На ветках с положительным остатком событие сохраняет "
        "исходный барьер во всех 20 случаях. В четырех из них известна условная ставка "
        "при сроке выплаты вне горизонта, в остальных 16 неизвестна сама ставка или ее денежная шкала",
        "",
        "| Год | Первая возможная нехватка цены оценки | Первое возможное препятствие для нового начисления | Обе зависимости |",
        "| --- | --- | --- | --- |",
    ])
    for year in YEARS:
        first = {row["dependence"]: row for row in result["first_gaps"] if row["year"] == year}
        values = [f"{first[name]['date']} ({first[name]['keys']} ключей за год)"
                  for name in ("VALUATION", "NEW_ACCRUAL", "BOTH")]
        text.append(f"| {year} | " + " | ".join(values) + " |")
    text.extend([
        "",
        f"На {witness['date']} условная оценка одной акции {witness['security_id']} равна "
        f"{usd(witness['valuation_cents'])} USD. Условная ставка дивиденда "
        f"{witness['conditional_rate_usd'].replace('.', ',')} USD на акцию сохранена отдельно. "
        "По этому ключу событие остается STOP, дата фактического зачисления и расходуемость UNKNOWN. "
        f"На {diagnostic['date']} для {diagnostic['security_id']} цена кандидата "
        f"{usd(diagnostic['candidate_cents'])} USD остается диагностической из-за неустановленной "
        "денежной шкалы. При положительном остатке в этом случае остаются обе зависимости",
        "",
        "Границы условны на достижении фазы. Фактические остатки, цены сделок, зачисления "
        "и прохождение конкретного дня остаются UNKNOWN. Прежние права могут требовать "
        "подтверждения выплаты после выбытия бумаги. "
        "[Протокол](../../../RECOVERY.md), [очередь](../../../queue.csv), "
        "[опубликованная проекция](../../../shared/recovery.csv)",
    ])
    return "\n".join(text) + "\n"


def reproduce(root, output):
    hashes = verify_inputs(root)
    inputs = load_inputs(root)
    results = run_study(inputs)
    checks = author_probes(inputs, results)
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "prices.csv", results["prices"], PRICE_FIELDS)
    for name in ("gaps", "coverage", "focus", "cases", "first_gaps"):
        write_csv(output / f"{name}.csv", results[name])
    write_csv(output / "checks.csv", checks)
    summary = dict(source_sha=SOURCE, inputs_sha256=hashes, status="OK",
                   price_keys=len(results["prices"]), queue_price_keys=len(results["gaps"]),
                   focus_keys=len(results["focus"]), case_rows=len(results["cases"]),
                   recovered_prices=results["outcomes"], conditional_scope=results["coverage"],
                   per_year=results["year_summary"], first_gaps=results["first_gaps"], probes=checks,
                   actual_position="UNKNOWN", actual_payment="UNKNOWN", actual_execution="UNKNOWN",
                   actual_day_status="UNKNOWN", market_run="NOT_GRANTED", market_calls=0, optimizer_calls=0)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
                                         + "\n", encoding="utf-8")
    (output / "section.md").write_text(markdown(results), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        reproduce(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    except Refusal as error:
        print(json.dumps(dict(status=error.status, issues=[error.issue]), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from error
