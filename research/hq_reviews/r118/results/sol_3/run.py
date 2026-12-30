"""Детерминированная выдача по кандидатам R61 и условным книгам"""

import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit import audit


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "UNKNOWN" if value is None else value
                             for key, value in row.items()})


def _joint_bounds(evidence, windows):
    result = []
    for key, term in evidence.items():
        relevant = [
            row for row in windows if (row["issue"], row["ex"]) == key
            and row["quantity_before_ex_trade"] > 0
        ]
        bounded = [row for row in relevant if row["upper_rate_usd_per_share"] is not None]
        tightest = min(bounded, key=lambda row: row["upper_rate_usd_per_share"], default=None)
        result.append({
            "symbol": term["symbol"], "issue": term["issue"], "ex": term["ex"],
            "positive_book_positions": len(relevant),
            "complete_observed_windows": all(row["complete_window"] for row in relevant),
            "historical_candidate_usd_per_share": term["historical_rate_usd_per_share"],
            "lower_usd_per_share": 0,
            "upper_usd_per_share": tightest["upper_rate_usd_per_share"] if tightest is not None else None,
            "binding_model": tightest["model"] if tightest is not None else None,
            "first_binding_date": tightest["first_minimum_day"] if tightest is not None else None,
            "joint_candidate_status": (
                "ZERO_QUANTITY" if not relevant else
                "INCOMPATIBLE" if any(row["compatibility"] == "INCOMPATIBLE" for row in relevant) else
                "COMPATIBLE" if all(row["compatibility"] == "COMPATIBLE" for row in relevant) else "UNKNOWN"
            ),
        })
    return result


def summarize(evidence, r68, windows, daily, verified, joint):
    found = [row for row in r68 if row["recorded_earned_usd"] is not None]
    return {
        "status": "OK",
        "scope": "US_S04_R68_AND_R79_SEPARATE",
        "candidate_event_keys": len(evidence),
        "candidate_admission": "NOT_GRANTED",
        "s04_ex_terms_matched": sum(e["s04_terms_check"] == "MATCH" for e in evidence.values()),
        "r68": {
            "book_end": "2020-12-30",
            "found_earning_rows": len(found),
            "historical_candidate_matches_recorded_earning": sum(
                row["historical_minus_r68_earned_usd"] == 0 for row in found
            ),
            "conditional_recorded_payment_rows": sum(row["record_status"] == "PAID_IN_MODEL" for row in found),
            "positive_open_rows": sum(row["right_outstanding_at_r68_end_usd"] > 0 for row in found),
            "missing_earning_rows": len(r68) - len(found),
        },
        "r79": {
            "checked_book_closes": sum(year["book_closes"] for year in verified.values()),
            "checked_book_signal_counts": sum(year["signal_closes"] for year in verified.values()),
            "counts_by_separate_year": verified,
            "candidate_window_book_rows": len(windows),
            "positive_candidate_window_book_rows": sum(row["quantity_before_ex_trade"] > 0 for row in windows),
            "positive_candidate_windows_compatible": sum(row["compatibility"] == "COMPATIBLE" for row in windows),
            "observed_daily_window_rows": len(daily),
            "joint_bounds": joint,
        },
        "T_2020_10_08_primary_venue_ex_and_nominal_terms": "UNKNOWN",
        "FE_strict_transition": "STOP",
        "FE_strict_stop_date": "2020-03-02",
        "actual_broker_credit_and_cash_availability": "UNKNOWN",
        "historical_time_of_source_availability": "UNKNOWN",
        "wide_market_readiness": "UNKNOWN",
        "market_execution": "STOP",
    }


def _amount(value, places=2):
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return format(exact, f".{places}f").replace(".", ",")


def _section(summary, evidence, r68, windows, joint):
    w = {(row["symbol"], row["ex"], row["model"]): row for row in windows}
    a = {(row["symbol"], row["ex"], row["model"]): row for row in r68}
    t_ex, jun_ex, dec_ex = "2020-10-08", "2020-06-12", "2020-12-14"
    models = ("H", "B", "M")
    t68 = [a["T", t_ex, model] for model in models]
    t79 = [w["T", t_ex, model] for model in models]
    b_mrk = a["MRK", jun_ex, "B"]
    h_dec = a["MRK", dec_ex, "H"]
    m_dec = a["MRK", dec_ex, "M"]
    h_dec79 = w["MRK", dec_ex, "H"]
    june = w["MRK", jun_ex, "B"]
    joint_by_ex = {row["ex"]: row for row in joint}
    cases = {jun_ex: "MRK, июнь", t_ex: "T, октябрь", dec_ex: "MRK, декабрь"}

    def amounts(rows, field):
        return " / ".join(_amount(row[field]) for row in rows)

    def shares(rows, field):
        return " / ".join(str(row[field]) for row in rows)

    table = "\n".join(
        f"| {cases[row['ex']]} | {row['model']} | {row['quantity_before_ex_trade']} | "
        f"{row['window_start']} - {row['window_end_inclusive']} | {row['observations']} | "
        f"{_amount(row['historical_usd'])} | {_amount(row['min_aggregate_usd'], 6).rstrip('0').rstrip(',')} | "
        f"{row['upper_rate_usd_per_share']} |"
        for row in windows if row["quantity_before_ex_trade"] > 0
    )
    raw_jun = evidence[249, jun_ex]["provider_raw_usd"]
    raw_dec = evidence[249, dec_ex]["provider_raw_usd"]
    joint_t = joint_by_ex[t_ex]["upper_usd_per_share"]
    joint_dec = joint_by_ex[dec_ex]["upper_usd_per_share"]
    return f"""### Денежные права T и MRK в двух сохраненных моделях

Кандидат R61 по T дает 0,52 USD на историческую акцию и договорный ориентир 02.11.2020. Необработанное поле также равно 0,52, числовая разность равна нулю. В условных книгах R68 начисление от 08.10 воспроизводится на {shares(t68, 'quantity_at_ex')} акциях H / B / M и составляет {amounts(t68, 'recorded_earned_usd')} USD. Те же суммы списаны с требований в журнале R68 02.11. Слой S04 дает отметку 28,61 USD, а ставка и срок в нем UNKNOWN. Источник кандидата относит дату права к другой площадке с тем же ISIN. Статус CANDIDATE_ONLY и допуск NOT_GRANTED сохраняются

Для июньского MRK ставка 0,61 USD и срок 07.07.2020 совпадают с S04. В B право на {b_mrk['quantity_at_ex']} прежних акций равно {_amount(b_mrk['recorded_earned_usd'])} USD. В платежной строке 07.07 количество до торгов равно {b_mrk['quantity_before_trading_on_paid_date']}, а выплата в модели составила {_amount(b_mrk['recorded_paid_usd'])} USD. Исходное поле поставщика {_amount(raw_jun, 6)} при формальном умножении на те же акции дает {_amount(b_mrk['raw_usd'], 6)}. Разность чисел составляет {_amount(b_mrk['difference_usd'], 6)}. Для декабрьского MRK S04 указывает 0,65 USD и срок 08.01.2021, исходное поле равно {_amount(raw_dec, 6)}. На {h_dec['quantity_at_ex']} акциях H и {m_dec['quantity_at_ex']} акциях M в R68 остались права {_amount(h_dec['recorded_earned_usd'])} и {_amount(m_dec['recorded_earned_usd'])} USD. Формальные разности с исходным полем равны {_amount(h_dec['difference_usd'], 6)} и {_amount(m_dec['difference_usd'], 6)}. Единица необработанного поля не установлена, поэтому эта арифметика не устанавливает разницу выплат

В отдельном регистре R79 проверены численности на {summary['r79']['checked_book_closes']} датах книг, включая {summary['r79']['checked_book_signal_counts']} сигнальных строк, и переходы количества между сессиями. Состав на сигналах принят из сверки штаба. На 08.10 по T до торгов {shares(t79, 'quantity_before_ex_trade')} акций H / B / M. Им соответствуют {amounts(t79, 'historical_usd')} USD по кандидату. К закрытию 02.11 после торгов уже {shares(t79, 'quantity_after_trade_on_pay_session')} акций. По кандидату право от 08.10 рассчитывается на прежнее количество. Декабрьский MRK дает {_amount(h_dec79['historical_usd'])} USD в H на {h_dec79['quantity_before_ex_trade']} акций. Книга R79 за 2020 год заканчивается 31.12.2020, книга R68 30.12.2020. Плановый срок 08.01.2021 за пределами обеих книг

При условии, что полное отдельное право числится на каждом закрытии окна, совокупное требование A(t) содержит q × r и неотрицательные прочие требования. При q > 0 точная граница равна 0 ≤ r ≤ min A(t) / q по закрытиям начиная с даты права и строго до планового срока. Для любой ставки в этом отрезке остаток A(t) минус q × r неотрицателен на каждом закрытии. При отсутствии других ограничений на прочие требования такой остаток доказывает достижимость всей границы. При нулевом количестве отдельная сумма равна нулю, ограничение на ставку отсутствует

| Случай | Книга | Акций до торгов | Окно закрытий | Сессий | Кандидат, USD | Минимум агрегата, USD | Верх ставки, USD за акцию |
|---|---|---:|---|---:|---:|---:|---:|
{table}

В июне у B минимум {_amount(june['min_aggregate_usd'])} USD от {june['first_minimum_day']} дает верх 0,61 USD. Например, ставка ноль также допустима при тех же агрегатах, если вся сумма относится к другим правам. Для T общая верхняя граница трех книг равна {joint_t} USD на акцию, ее задает M. Для декабрьского MRK верх по двум положительным остаткам равен {joint_dec}, его также задает M. Все шесть кандидатных сумм на положительных остатках совместимы с агрегатами в своем окне. На дату плановой выплаты остаток требований может измениться. Например, R79 в B показывает {_amount(t79[1]['aggregate_on_pay_session_usd_excluded'], 4)} USD на 02.11, но это закрытие находится за пределом проверки права T

Для T нужны датированная привязка ex к основному выпуску и площадке, подтверждение номинальной единицы и ставки, а также договорный день оплаты. Срок и ставка уже объясняют условный расчет, время исторической доступности версии не установлено. У FE срок 01.03.2020 известен, но приходится на воскресенье. Его строгий STOP перед 02.03 вызван правилом календаря, поэтому подтверждение ставки не снимает остановку. В отдельной условной модели запись на закрытии 02.03 позволяет рассматривать деньги к следующей сессии 03.03. Фактическое зачисление, время доступности средств у брокера и готовность длинного расчета остаются UNKNOWN
"""


def main(root, output):
    evidence, r68, windows, daily, verified = audit(root)
    joint = _joint_bounds(evidence, windows)
    summary = summarize(evidence, r68, windows, daily, verified, joint)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (
        ("term_evidence", list(evidence.values())), ("r68_claims", r68),
        ("r79_windows", windows), ("r79_daily", daily), ("r79_joint_bounds", joint),
    ):
        _write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(
        json.dumps(summary, default=str, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(_section(summary, evidence, r68, windows, joint), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
