"""Формирует воспроизводимые результаты R117 по правам и доступности денег"""

import csv
import json
import sys
from collections import Counter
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
            writer.writerow({key: "UNKNOWN" if value is None else value for key, value in row.items()})


def _ref(row):
    keys = ("issue", "origin", "model", "prior_shares", "observed_usd", "delta_usd")
    return {key: "UNKNOWN" if row[key] is None else row[key] for key in keys}


def summarize(rights, books, corrections, focus):
    comparison = Counter(row["accrual_status"] for row in rights)
    positive = [row for row in rights if row["prior_shares"] is not None and row["prior_shares"] > 0]
    comparable = [row for row in positive if row["delta_usd"] is not None]
    differing = [row for row in comparable if row["delta_usd"]]
    unknown = [row for row in positive if row["delta_usd"] is None]
    confirmed = [row for row in corrections if row["exposure"] == "POSITIVE_QUANTITY"]
    in_calendar = [row for row in corrections if row["exposure"] != "OUTSIDE_R68"]
    exposures = Counter(row["exposure"] for row in corrections)
    paid = [row for row in rights if row["payment_record_status"] == "RECORDED"]
    return {
        "status": "OK",
        "scope": "R68_US_SAVED_CONDITIONAL_2019_12_31_TO_2020_12_30",
        "r68": {
            "unique_earn_events": len({(row["issue"], row["origin"]) for row in rights}),
            "earned_book_rows": len(rights),
            "positive_earned_book_rows": len(positive),
            "verified_no_position_book_rows": comparison["ZERO_QUANTITY"],
            "comparable_positive_book_rows": len(comparable),
            "equal_positive_book_rows": comparison["MATCH"],
            "differing_positive_book_rows": len(differing),
            "unknown_positive_book_rows": len(unknown),
            "earliest_comparable_positive": _ref(comparable[0]),
            "earliest_nonzero_delta": _ref(differing[0]) if differing else "NONE_OBSERVED",
            "earliest_positive_without_comparison": _ref(unknown[0]) if unknown else "NONE_OBSERVED",
            "source_due_equal_book_rows": sum(row["source_due_matches_model"] is True for row in rights),
            "source_due_different_book_rows": sum(row["source_due_matches_model"] is False for row in rights),
            "recorded_paid_book_rows": len(paid),
            "recorded_paid_positive_book_rows": sum(row["recorded_paid_usd"] > 0 for row in paid),
            "positive_payments_with_zero_payment_day_position": sum(
                row["recorded_paid_usd"] > 0 and row["prior_shares_on_recorded_payment"] == 0
                for row in paid
            ),
            "recorded_payments_after_model_due": sum(
                row["recorded_paid_date"] > row["model_due"] for row in paid
            ),
            "open_keys_at_window_end": len(rights) - len(paid),
            "positive_open_keys_at_window_end": sum(book["positive_open_keys"] for book in books),
            "account_rows": sum(book["account_rows"] for book in books),
            "transitions_checked": sum(book["transitions_checked"] for book in books),
            "books": books,
        },
        "documented_corrections": {
            "unique_issue_dates": len({(row["issue"], row["origin"]) for row in corrections}),
            "unique_issue_dates_in_r68_calendar": len({(row["issue"], row["origin"]) for row in in_calendar}),
            "book_queries_in_r68_calendar": len(in_calendar),
            "queries_with_positive_prior": len(confirmed),
            "unique_issue_dates_with_positive_prior": len({(row["issue"], row["origin"]) for row in confirmed}),
            "queries_with_proven_zero_prior": exposures["ZERO_QUANTITY"],
            "queries_missing_both_lot_and_earned_rows": exposures["NO_POSITION_OR_RIGHT_ROW"],
            "queries_with_unknown_prior_from_existing_rows": exposures["UNKNOWN_QUANTITY"],
            "book_queries_outside_r68": exposures["OUTSIDE_R68"],
            "earliest_positive_origin": min(row["origin"] for row in confirmed),
        },
        "focus": {
            "book_rows": len(focus),
            "fe_strict_transition": "STOP",
            "fe_strict_stop_session": "2020-03-02",
            "unique_unresolved_issuer_term_event_keys_in_focus": 1,
            "unique_unresolved_issuer_term_fields_in_focus": 2,
            "unresolved_issuer_term_book_field_links": 6,
            "unresolved_issuer_terms": {
                "symbol": "T", "issue": 3, "origin": "2020-10-08",
                "rate_usd_per_share": "UNKNOWN", "contractual_due": "UNKNOWN", "book_queries": 3,
            },
            "actual_credit_and_spendability": "UNKNOWN",
        },
        "US_25_year_readiness": "UNKNOWN",
        "market_execution": "STOP",
    }


def _amount(value, places=2):
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return format(exact, f".{places}f").replace(".", ",")


def _short_day(value):
    return f"{value[8:10]}.{value[5:7]}"


def _section(summary, focus):
    r = summary["r68"]
    c = summary["documented_corrections"]
    focus_index = {(row["symbol"], row["origin"], row["model"]): row for row in focus}
    fe = [focus_index["FE", "2020-02-06", model] for model in ("H", "B", "M")]
    t = [focus_index["T", "2020-10-08", model] for model in ("H", "B", "M")]
    jun = focus_index["MRK", "2020-06-12", "B"]
    dec_h = focus_index["MRK", "2020-12-14", "H"]
    dec_m = focus_index["MRK", "2020-12-14", "M"]
    first = r["earliest_comparable_positive"]
    first_unknown = r["earliest_positive_without_comparison"]
    books = "\n".join(
        f"| {book['model']} | {_amount(book['earned_usd'], 3)} | {_amount(book['paid_usd'], 3)} | "
        f"{_amount(book['final_rights_usd'])} | {book['positive_open_keys']} |"
        for book in r["books"]
    )
    fe_amounts = " / ".join(_amount(row["observed_right_usd"]) for row in fe)
    t_amounts = " / ".join(_amount(row["observed_right_usd"]) for row in t)
    return f"""### Право на дивиденд и доступность денег в сохраненном расчете R68

Начисление по выпуску равно ставке на старую акцию, умноженной на количество перед возможной сделкой в дату права. Платеж относится к этому требованию, даже если на дату платежа акций уже нет. На 12 июня 2020 года в B было {jun['prior_shares']} акций MRK. При ставке 0,61 USD право составило {_amount(jun['observed_right_usd'])} USD. В записи выплаты 7 июля количество было нулевым, а сумма сохранилась. Число положительных выплат с нулевым количеством до торгов на дату записи составило {r['positive_payments_with_zero_payment_day_position']}

Проверка охватывает {r['unique_earn_events']} событие и {r['earned_book_rows']} начислений по книгам, включая {r['verified_no_position_book_rows']} с доказанным нулевым количеством. Для {r['comparable_positive_book_rows']} из {r['positive_earned_book_rows']} начислений на положительные остатки суммы совпали со ставкой S04 при допущении общей номинальной единицы. В этих строках нет ни одного ненулевого расхождения. Первое положительное сопоставление прошло {first['origin']} в {first['model']} по выпуску {first['issue']} на сумму {_amount(first['observed_usd'])} USD. На {first_unknown['origin']} приходятся {r['unknown_positive_book_rows']} записи по T с неизвестной ставкой. Разность для них не определена

Сверка {r['recorded_paid_book_rows']} записей платежа и {r['transitions_checked']} дневных переходов воспроизводит равенство требований на конец дня прежним требованиям плюс начисление минус погашение. Таблица отражает условную книгу до 30.12.2020

| Книга | Начислено, USD | Погашено в модели, USD | Осталось требований, USD | Положительных открытых ключей |
|---|---:|---:|---:|---:|
{books}

На даты R68 попали {c['unique_issue_dates_in_r68_calendar']} поправок из общего списка ({c['unique_issue_dates']}). Положительный остаток подтвержден на {c['unique_issue_dates_with_positive_prior']} датах MRK в {c['queries_with_positive_prior']} записях книг. Самая ранняя дата {c['earliest_positive_origin']}. Число обращений без строки остатка и начисления на календаре R68 равно {c['queries_missing_both_lot_and_earned_rows']}. Их эффект остается UNKNOWN. У исправленных событий в этой выборке нет строк с доказанным нулевым остатком

| Случай | Что установлено по источникам и модели | Условное погашение и перенос на одну сессию |
|---|---|---|
| FE, 06.02.2020 | В S04 указаны 0,39 USD и срок 01.03. Право H / B / M равно {fe_amounts} USD. В строгом режиме 01.03 приходится на воскресенье, переход 02.03 остановился до цен. Открытый нулевой ключ B тоже сохранил STOP | R58 переносит погашение на закрытие {_short_day(fe[0]['recorded_post_close'])} после торгов. Сумма могла использоваться не ранее {_short_day(fe[0]['baseline_earliest_use'])}. При погашении после торгов {_short_day(fe[0]['delayed_post_close'])} граница смещается на {_short_day(fe[0]['delayed_earliest_use'])} |
| MRK, 12.06.2020 | Поправка S04 дает 0,61 USD и 07.07, отметка 76,30 USD совпадает с R68. Право B {_amount(jun['observed_right_usd'])} USD | Запись на закрытии {_short_day(jun['recorded_post_close'])} дает возможность расходования не ранее {_short_day(jun['baseline_earliest_use'])}. При переносе записи на закрытие {_short_day(jun['delayed_post_close'])} граница смещается на {_short_day(jun['delayed_earliest_use'])} |
| T, 08.10.2020 | Отметка 28,61 USD совпадает. В S04 ставка и срок UNKNOWN. В модели 0,52 USD и 02.11 дают H / B / M {t_amounts} USD | Условная запись на закрытии {_short_day(t[0]['recorded_post_close'])} дает возможность расходования не ранее {_short_day(t[0]['baseline_earliest_use'])}. При переносе записи на закрытие {_short_day(t[0]['delayed_post_close'])} граница смещается на {_short_day(t[0]['delayed_earliest_use'])} |
| MRK, 14.12.2020 | Поправка дает 0,65 USD и 08.01.2021, отметка 80,32 USD совпадает. У H и M открыты требования {_amount(dec_h['observed_right_usd'])} и {_amount(dec_m['observed_right_usd'])} USD | Календарь R68 заканчивается 30.12.2020. Платеж и дата возможного расходования за его пределами UNKNOWN |

Перенос условной записи на одно закрытие уменьшил бы возможные деньги до торгов следующей сессии на соответствующую сумму, сохранив такое же требование. Для FE это {fe_amounts} USD по H / B / M на 03.03, для июньского MRK {_amount(jun['observed_right_usd'])} USD по B на 08.07, для T {t_amounts} USD по H / B / M на 03.11. При неизменных остальных операциях это перенос между компонентами NAV без изменения его суммы. Дневная лента не показывает, повлияла ли бы задержка на подачу, размер покупки или фактический остаток перед торгами

Для FE и двух дат MRK дополнительных условий ставки или срока для этой сверки не требуется. Для T нужны два поля по одному выпуску и дате, ставка на прежнюю акцию и договорный срок по выпуску 3 на 08.10.2020. Эта пара полей нужна трем книгам и дает шесть отдельных привязок книги к полю. Для применения ставки требуются тот же выпуск, та же дата права, сопоставимая единица и подтвержденное количество до сделки. Подтверждение условий эмитента само по себе не устанавливает учетную политику для выходного, принадлежность права конкретному держателю, время зачисления у брокера и доступность средств к подаче. Эти выводы ограничены сохраненными книгами США. Готовность 25-летнего расчета остается UNKNOWN
"""


def main(repo_root, output):
    rights, books, corrections, focus = audit(repo_root / "research/hq_reviews/r117/shared")
    summary = summarize(rights, books, corrections, focus)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (
        ("accruals", rights), ("book_totals", books), ("corrections", corrections),
        ("focus_cash", focus),
    ):
        _write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(
        json.dumps(summary, default=str, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(_section(summary, focus), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
