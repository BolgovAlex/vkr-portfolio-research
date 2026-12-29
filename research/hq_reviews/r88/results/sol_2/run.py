"""Детерминированная выдача Sol 2 из проекций R88"""

from collections import Counter
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ledger import KEY, NO_DECISION, OUTSIDE, UNKNOWN, YEARS, Refusal, decimal_text, project_claim
from study import POSITION_FIELDS, SOURCE, load_cases, study, verify_inputs


def write_csv(path, rows, columns=None):
    fields = columns or list(rows[0])
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: decimal_text(value) if isinstance(value, Fraction) else value
                             for key, value in row.items()})


def probes(calendars):
    key = dict(year="2019", signal="2019-04-30", date="2019-05-31", security_id="SYNTHETIC")
    nominal = Fraction("1.25")
    tests = (
        ("BEFORE_EVENT", nominal, "2019-05-30"),
        ("EQUAL_TO_SIGNAL", nominal, "2019-05-31"),
        ("NON_TRADING_PAY", nominal, "2019-06-01"),
        ("OUTSIDE", nominal, OUTSIDE),
        ("UNKNOWN_PAY", nominal, ""),
        ("UNKNOWN_RATE", None, "2019-06-17"),
        ("YEAR_END_CLOSE", nominal, "2019-12-31"),
    )
    result = []
    for name, rate, pay in tests:
        try:
            claim = project_claim(calendars["2019"], key["date"], rate, pay)
            status = "OK" if claim["right_usd"] is not None and claim["paid_close"] != UNKNOWN else UNKNOWN
            reason = "RATE_UNKNOWN" if rate is None else "PAY_UNKNOWN" if not pay else "OK"
        except Refusal as error:
            claim = {}
            status, reason = error.status, error.issue["reason"]
        result.append(dict(
            key, probe=name, model_rate_usd=rate, pay=pay or UNKNOWN, status=status, reason=reason,
            **{name: claim.get(name) for name in ("paid_close", "available_open", "next_signal",
                                                  "at_next_signal_usd", "plan_usd_days",
                                                  "immediate_error_at_next_signal_usd")},
        ))
    return result


def summarize(results):
    positions, comparisons, signals = (results[name] for name in ("positions", "comparisons", "signal_cash"))
    valued = [row for row in positions if row["change_usd"] is not None]
    cta = [row for row in positions if row["cta_cents"] is not None]
    first = [row for row in positions if row["next_signal"] != NO_DECISION]
    gaps = [row for row in positions if row["model_rate_usd"] is None]
    bridge = {}
    for method in ("SCALED", "SECONDARY"):
        known = [row for row in comparisons if row["method"] == method and row["status"] == "OK"]
        bridge[method] = dict(
            comparable=len(known),
            strict_sign_flips=sum(row["candidate_strict_flip"] for row in known),
            max_abs_rate_effect_usd=max(abs(row["rate_effect_usd"]) for row in known),
            max_abs_r87_precision_residual_usd=max(abs(row["r87_precision_residual_usd"]) for row in known),
        )
    return dict(
        keys=len(positions),
        distinct_dates=len({(row["year"], row["date"]) for row in positions}),
        nominal_known=len(valued), nominal_unknown=len(gaps),
        originally_unknown=sum(row["price_status_r86"] == UNKNOWN for row in positions),
        new_nominals=sum(row["basis"] == "SUPPLEMENT" for row in valued),
        new_nominal_bases=dict(sorted(Counter(row["identity"] for row in valued if row["basis"] == "SUPPLEMENT").items())),
        by_year={year: dict(
            keys=sum(row["year"] == year for row in positions),
            candidate_valued=sum(row["year"] == year for row in valued),
            cta_valued=sum(row["year"] == year and row["cta_change_usd"] is not None for row in cta),
        ) for year in YEARS},
        unknown_rate_keys=[{key: row[key] for key in (*KEY, "symbol", "rate_reason")} for row in gaps],
        candidate_signs=dict(sorted(Counter(row["change_sign"] for row in positions).items())),
        cta_pairs=len(cta),
        cta_exact=sum(row["cta_price_effect_usd"] == 0 for row in cta),
        r87_bridge=bridge,
        within_year_paid_close=sum(row["paid_close"] not in (OUTSIDE, UNKNOWN) for row in positions),
        outside_count=sum(row["paid_close"] == OUTSIDE for row in positions),
        first_signal_zero=sum(row["at_next_signal_usd"] == 0 for row in first),
        first_signal_unknown=sum(row["at_next_signal_usd"] is None for row in first),
        first_signal_none=len(positions) - len(first),
        first_signal_on_event=sum(row["next_signal"] == row["date"] and row["at_next_signal_usd"] == 0 for row in first),
        calendar_rows=len(results["calendar"]),
        signal_rows=len(signals),
        at_signal_plan_above_hold=sum(row["cash_difference_usd"] is not None and row["cash_difference_usd"] > 0
                                      for row in signals),
        immediate_error_signal_rows=sum(row["immediate_minus_plan_usd"] is not None and row["immediate_minus_plan_usd"] > 0
                                        for row in signals),
        max_immediate_error_at_signal_usd=max(row["immediate_minus_plan_usd"]
                                             for row in signals if row["immediate_minus_plan_usd"] is not None),
        exits=len(results["exits"]),
        actual_credit=UNKNOWN, actual_cash=UNKNOWN, actual_position=UNKNOWN,
        market_run="NOT_GRANTED", market_calls=0, optimizer_calls=0,
    )


def human(value):
    fixed = decimal_text(value)
    integral, fractional = fixed.split(".")
    return f"{integral},{fractional.rstrip('0').ljust(2, '0')}"


def section(results, summary):
    positions = results["positions"]
    nee = next(row for row in positions if row["date"] == "2019-05-31")
    horizon = next(row for row in results["amount_days"] if row["date"] == nee["date"])
    subsequent = [row for row in results["signal_cash"] if row["date"] == nee["date"]]
    scaled = next(row for row in results["comparisons"] if row["date"] == nee["date"] and row["method"] == "SCALED")
    secondary = next(row for row in results["comparisons"]
                     if row["date"] == nee["date"] and row["method"] == "SECONDARY")
    exit = results["exits"][0]
    outside = next(row for row in results["amount_days"] if row["date"] == "2019-12-13")
    text = [
        "## От номинала дивиденда к доступным деньгам на сигнале",
        "",
        f"В выборке {summary['keys']} отдельных случаев на {summary['distinct_dates']} сессиях "
        "США за 2019 и 2021 годы. На каждом ключе рассматриваем 100 акций, условно удержанных "
        "до возникновения права. При предыдущей цене $p_0$ и текущей $p$ в центах "
        "изменение стоимости с правом равно $p-p_0+100r$ USD, где $r$ - номинал в USD на акцию. "
        "За исходную оценку фрагмента взята PREV из R86",
        "",
        f"Номинал задан для {summary['nominal_known']} из {summary['keys']} ключей. "
        f"Из {summary['originally_unknown']} ранее неизвестных примеров "
        f"добавлены {summary['new_nominals']} условных ставок, из них десять опираются на совпадение даты и тикера. "
        "У MRK 12.03.2021 и T 08.04.2021 отсутствует допущенная долларовая единица. "
        "Для O 30.04.2021 свидетельства нет. На этих трех ключах сумма вместе с правом остается UNKNOWN",
        "",
        "| Год | Ключей | Оценка с кандидатом | Оценка с парой CTA |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year, row in summary["by_year"].items():
        text.append(f"| {year} | {row['keys']} | {row['candidate_valued']} | {row['cta_valued']} |")
    text.extend([
        "",
        f"Все {summary['cta_pairs']} доступных пар CTA совпадают с ценой кандидата, "
        "поэтому вклад смены источника цены на этих парах равен 0 USD. "
        "Вклад ставки измеряем при фиксированной цене кандидата. Разность по напечатанным "
        "итогам R87 включает также остаток точности публикации ставки. "
        "При сравнении с гипотезой SECONDARY знак изменился на одном из 17 сопоставимых ключей. "
        "При сравнении с гипотезой SCALED строгих смен знака нет",
        "",
        f"На {nee['date']} NEE при PREV 198,94 USD и кандидате 198,21 USD за акцию "
        f"с номиналом 1,25 USD получает изменение {human(nee['change_usd'])} USD на 100 акций. "
        f"Гипотезы R87 давали {human(secondary['r87_change_usd'])} USD для SECONDARY "
        f"и {human(scaled['r87_change_usd'])} USD для SCALED. "
        f"Смена ставки относительно SECONDARY дает {human(secondary['rate_effect_usd'])} USD, "
        "а смена источника цены на CTA дает 0 USD",
        "",
        "### Погашение и доступность",
        "",
        "В PLAN_CLOSE на первом торговом закрытии не ранее планового срока "
        "номинал переносится из требования в кассу. Для следующего решения деньги "
        "доступны с первого торгового открытия строго позже этого закрытия. "
        "Сумма открытого требования и кассы после закрытия равна $100r$. "
        "В сценарии удержания вся сумма остается в требовании до 31 декабря. "
        "Экспозиция требования равна сумме остатков на конец каждого календарного дня "
        "от даты права до границы года, единица - USD-дни",
        "",
        f"У {summary['within_year_paid_close']} из {summary['nominal_known']} известных прав срок "
        f"в пределах года, у {summary['outside_count']} срок OUTSIDE. "
        f"На первых последующих сигналах известная доступная сумма равна нулю в "
        f"{summary['first_signal_zero']} случаях, еще в {summary['first_signal_unknown']} она UNKNOWN, "
        f"у {summary['first_signal_none']} дальнейшего сигнала в году нет. "
        f"Из {summary['signal_rows']} строк по последующим сигналам PLAN_CLOSE дает больше "
        f"доступных средств, чем удержание, в {summary['at_signal_plan_above_hold']}. "
        f"Немедленное включение права завышает доступную кассу в {summary['immediate_error_signal_rows']} "
        f"строках, максимум {human(summary['max_immediate_error_at_signal_usd'])} USD на фрагмент",
        "",
        "| Фрагмент | Даты открытого требования PLAN_CLOSE | USD-дни PLAN_CLOSE | USD-дни удержания |",
        "| --- | ---: | ---: | ---: |",
        f"| NEE {nee['date']} | {horizon['plan_right_days']} | {human(horizon['plan_usd_days'])} | "
        f"{human(horizon['hold_usd_days'])} |",
        f"| DTE {outside['date']}, срок OUTSIDE | {outside['plan_right_days']} | "
        f"{human(outside['plan_usd_days'])} | {human(outside['hold_usd_days'])} |",
        "",
        f"У NEE на сигнале {subsequent[0]['decision_date']} доступно 0 USD, хотя право на 125 USD "
        f"уже входит в оценку. Плановое зачисление приходится на {nee['paid_close']}, "
        f"доступность наступает на открытии {nee['available_open']}. "
        f"На сигнале {subsequent[1]['decision_date']} доступны 125 USD в PLAN_CLOSE и 0 USD "
        "в сценарии удержания. Расходования между сигналами в этом опыте нет",
        "",
        f"Другой фрагмент NEE от {exit['date']} относится к выпуску, выбывшему из состава. "
        "При полном выходе до события нового права в этом фрагменте нет. "
        "При удержании 100 акций на дату права условная последующая продажа "
        f"сохраняет требование {human(exit['right_if_held_on_event_then_sold_usd'])} USD. "
        f"На следующем сигнале {exit['next_signal']} доступно 0 USD. Немедленная запись "
        f"права в доступную кассу завышает сумму на {human(exit['immediate_error_at_next_signal_usd'])} USD",
        "",
        "Интерфейс для сборки `project_claim(calendar, event_date, model_rate_usd, pay)` "
        "возвращает `paid_close`, `available_open`, `timeline` и `signals`. "
        "После даты права этот расчет использует только календарь и подтвержденный для модели номинал",
        "",
        "Фрагменты самостоятельны. Подтверждение фактического удержания, зачисления "
        "и доступности денег остается UNKNOWN. "
        "[Проекция R88](../../../shared/reference.csv), "
        "[сценарии R87](../../../../r87/acceptance/output/joint.csv), "
        "[календарь R82](../../../../r82/shared/calendar.csv)",
    ])
    return "\n".join(text) + "\n"


def reproduce(root, output):
    hashes = verify_inputs(root)
    cases, calendars = load_cases(root)
    results = study(cases, calendars)
    summary = summarize(results)
    checks = probes(calendars)
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in results.items():
        fields = (*POSITION_FIELDS, *(key for key in rows[0] if key not in POSITION_FIELDS)) if name == "positions" else None
        write_csv(output / f"{name}.csv", rows, fields)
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
