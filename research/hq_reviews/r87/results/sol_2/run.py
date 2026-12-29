"""Детерминированная выдача Sol 2 из проекций R87"""

from collections import Counter
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ledger import KEY, YEARS, Refusal, amount, decimal_text, fragment, right_calendar, sign
from study import POSITION_FIELDS, SOURCE, THRESHOLD_FIELDS, load_cases, study, verify_inputs


def write_csv(path, rows, fields=None):
    columns = fields or list(rows[0])
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: decimal_text(value) if isinstance(value, Fraction) else value
                             for key, value in row.items()})


def probes(calendar):
    key = ("2021", "2021-11-30", "2021-12-09", "SYNTHETIC")
    common = dict(zip(KEY, key, strict=True))
    result = []
    rate = Fraction("0.415")
    for name, price, used_rate in (
        ("UNKNOWN_PRICE", None, rate),
        ("UNKNOWN_RATE", 2876, None),
        ("ZERO_RATE", 2917, Fraction(0)),
        ("AT_THRESHOLD", Fraction("2875.5"), rate),
        ("ONE_CENT_LOWER_SIDE", 2875, rate),
        ("ONE_CENT_UPPER_SIDE", 2876, rate),
    ):
        book = fragment(2917, price, used_rate)
        result.append(dict(common, probe=name, price_cents=price, rate_usd=used_rate,
                           right_usd=book["right_usd"], change_usd=book["change_usd"],
                           change_sign=sign(book["change_usd"]), status=book["status"], reason=book["reason"]))
    rows, trading, _ = calendar["2021"]
    payment = right_calendar(key, 100 * rate, "UNKNOWN", rows, max(trading))
    result.append(dict(common, probe="UNPROVEN_PAYMENT", price_cents=None, rate_usd=rate, right_usd=100 * rate,
                       change_usd=None, change_sign="UNKNOWN", status=payment["status"], reason=payment["reason"]))
    try:
        amount("-1", "synthetic/rate")
    except Refusal as error:
        result.append(dict(common, probe="INVALID_NEGATIVE_RATE", price_cents=None, rate_usd=None, right_usd=None,
                           change_usd=None, change_sign="UNKNOWN", status=error.status, reason=error.issue["reason"]))
    return sorted(result, key=lambda row: row["probe"])


def cash_text(value):
    fixed = decimal_text(value)
    integral, fractional = fixed.split(".")
    return f"{integral},{fractional.rstrip('0').ljust(2, '0')}"


def summarize(results):
    positions, thresholds, checks = (results[name] for name in ("positions", "thresholds", "signs"))
    available = [row for row in checks if row["status"] == "OK"]
    flips = [row for row in available if row["strict_flip"]]
    flip_keys = sorted({tuple(row[field] for field in KEY) for row in flips})
    return dict(
        focus_keys=len(positions),
        distinct_dates=len({(row["year"], row["date"]) for row in positions}),
        valuation_status=dict(sorted(Counter(row["status"] for row in positions).items())),
        by_year={year: dict(
            keys=sum(row["year"] == year for row in positions),
            valued=sum(row["year"] == year and row["status"] == "OK" for row in positions),
            valuation_unknown=sum(row["year"] == year and row["status"] == "UNKNOWN" for row in positions),
            break_even_rows=sum(row["year"] == year for row in thresholds),
        ) for year in YEARS},
        sensitivity_rows=len(results["sensitivity"]),
        unavailable_price_methods=sum(row["price_cents"] is None for row in results["sensitivity"]),
        break_even_rows=len(thresholds),
        positive_minimum=sum(row["break_even_usd"] > 0 for row in thresholds),
        zero_rate_sign=dict(sorted(Counter(row["zero_rate_sign"] for row in thresholds).items())),
        maximum_minimum_usd=max(row["break_even_usd"] for row in thresholds),
        known_right_comparisons=len(available),
        strict_flip_comparisons=len(flips),
        strict_flip_keys=[dict(zip(KEY, key, strict=True)) for key in flip_keys],
        known_right_zero_touches=sum(row["zero_touch"] for row in available),
        rights_calendar_rows=len(results["rights_calendar"]),
        rights_horizons=results["right_dates"],
        actual_payment="UNKNOWN", available_cash="UNKNOWN", actual_position="UNKNOWN",
        market_run="NOT_GRANTED", market_calls=0, optimizer_calls=0,
    )


def section(results, summary):
    observed = [row for row in results["positions"] if row["status"] == "OK"]
    maximum = max(results["thresholds"], key=lambda row: row["break_even_usd"])
    text = [
        "## Цена и право в оценке одной позиции",
        "",
        f"Рассмотрены {summary['focus_keys']} датированных ключей на {summary['distinct_dates']} сессиях "
        "США 2019 и 2021 годов. На каждом ключе условно удерживаются 100 акций, "
        "начальная оценка взята из PREV в R86. Фрагмент содержит одно рассматриваемое событие, сделок нет",
        "",
        "Если $p_0$ и $p$ - предыдущая и текущая цены в центах, а $r$ - разрешенная ставка "
        "в USD на акцию, то оценка входящих акций равна $100p_0/100$, оценка закрытия "
        "равна $100p/100$, а условное право равно $100r$. Изменение оцененной суммы "
        "в USD равно $100[(p-p_0)/100+r]$. Полная оценка требует известной цены и ставки",
        "",
        "| Дата | Выпуск | Вход, USD | Акции, USD | Право, USD | Всего, USD | Изменение, USD |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in observed:
        values = [cash_text(row[name]) for name in POSITION_FIELDS[4:]]
        text.append(f"| {row['date']} | {row['security_id']} | " + " | ".join(values) + " |")
    text.extend([
        "",
        f"Полная условная оценка доступна на {len(observed)} из {summary['focus_keys']} ключей. "
        f"На остальных {summary['valuation_status']['UNKNOWN']} известна входящая оценка, "
        "цена события и ставка остаются UNKNOWN. CANDIDATE, PREV, MEAN5, MED5 и PEERS "
        "проверены как сценарии цены с той же доступной информацией о праве",
        "",
        "### Какая ставка компенсирует падение цены",
        "",
        "Для выбранной цены сценария $p_m$ обозначим $t_m=(p_0-p_m)/100$. "
        "Минимальная неотрицательная ставка для сохранения суммы равна "
        r"$r_{\min}=\max(0,t_m)$. При $t_m>0$ на границе итоговое изменение равно нулю, "
        "а положительное изменение требует $r>t_m$. При $t_m=0$ нулевая ставка дает точное равенство. "
        "При $t_m<0$ итог уже положителен при нулевой ставке",
        "",
        f"На {summary['valuation_status']['UNKNOWN']} ключах доступны {summary['break_even_rows']} "
        f"из {summary['valuation_status']['UNKNOWN'] * 5} сочетаний с ценовыми конвенциями. "
        f"В {summary['positive_minimum']} доступных сочетаниях минимальная ставка положительна. "
        f"При нулевой ставке {summary['zero_rate_sign']['ZERO']} сочетаний дают равенство "
        f"и {summary['zero_rate_sign']['POSITIVE']} дают рост суммы. На {maximum['date']} "
        f"по {maximum['security_id']} для {maximum['method']} порог достигает "
        f"{decimal_text(maximum['break_even_usd']).replace('.', ',')} USD на акцию. "
        "Фактическая ставка на этом ключе остается UNKNOWN",
        "",
        "### Когда знак зависит от цены",
        "",
        f"При зафиксированном праве строгая смена знака обнаружена в {summary['strict_flip_comparisons']} "
        f"из {summary['known_right_comparisons']} доступных сравнений с допущенным закрытием, "
        f"на {len(summary['strict_flip_keys'])} из {len(observed)} ключей. "
        "На 09.12.2021 по CUSIP.69351T106 допущенные 28,60 USD за акцию и право 41,50 USD "
        "на 100 акций дают изменение -15,50 USD. При цене PREV те же акции и право "
        "дают +41,50 USD. Цена равенства 28,755 USD на акцию лежит между 28,75 и 28,76 USD. "
        "Эти соседние цены дают -0,50 и +0,50 USD соответственно",
        "",
        "По четырем дивидендам известна условная сумма, плановый срок лежит вне года. "
        f"Календарь содержит {summary['rights_calendar_rows']} строк права по календарным датам "
        "до последнего закрытия 31.12.2021 включительно. Для ключа 09.12.2021 CUSIP.69351T106 "
        "это 23 календарные даты и 16 торговых закрытий с учетом дня события. "
        "Право 41,50 USD сохраняется в условной оценке до последнего закрытия. "
        "Фактическая дата поступления и доступность суммы остаются UNKNOWN",
        "",
        "Расчет описывает отдельные фрагменты на фиксированных 100 акциях в данных разработки. "
        "Фактические позиции и поступления неизвестны. "
        "[Ключи и оценки R86](../../../../r86/acceptance/output/priority.csv), "
        "[проекция цены и ставки](../../../../r86/shared/recovery.csv)",
    ])
    return "\n".join(text) + "\n"


def reproduce(root, output):
    hashes = verify_inputs(root)
    cases, calendar = load_cases(root)
    results = study(cases, calendar)
    checks = probes(calendar)
    summary = summarize(results)
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "positions.csv", results["positions"],
              (*POSITION_FIELDS, *(name for name in results["positions"][0] if name not in POSITION_FIELDS)))
    write_csv(output / "thresholds.csv", results["thresholds"],
              (*THRESHOLD_FIELDS, *(name for name in results["thresholds"][0] if name not in THRESHOLD_FIELDS)))
    for name in ("sensitivity", "signs", "rights_calendar"):
        write_csv(output / f"{name}.csv", results[name])
    write_csv(output / "checks.csv", checks)
    payload = dict(source_sha=SOURCE, inputs_sha256=hashes, status="OK", **summary, probes=checks)
    (output / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False,
                                                     default=decimal_text) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(results, summary), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        reproduce(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    except Refusal as error:
        print(json.dumps(dict(status=error.status, issues=[error.issue]), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from error
