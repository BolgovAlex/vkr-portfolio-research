"""Офлайн-повтор документальных полей и отдельного состояния FE"""

import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import FE, PATCH_FIELDS, SOURCE_FIELDS, T, UNKNOWN, apply_strict_fe, build_patches


def _csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _write(path, rows, fields=None):
    if fields is None:
        fields = list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: UNKNOWN if row[k] is None else row[k] for k in fields})


def _compare(candidate, sources, patches):
    t = candidate[0]
    filing = next(doc for doc in sources if doc["evidence_id"] == "T_2020_Q3_10Q")
    definitions = [
        ("rate_usd", t["gross_per_historical_share"], filing["period_rate_usd"], "QUARTER_ONLY"),
        ("due_date", t["scheduled_pay_date"], UNKNOWN, "EVENT_NOTICE_MISSING"),
        ("record_date", UNKNOWN, UNKNOWN, "EVENT_NOTICE_MISSING"),
        ("ex_primary", f"{t['ex']} ({t['ex_scope']})", UNKNOWN, "PRIMARY_VENUE_NOTICE_MISSING"),
        ("issuer_paid_date", UNKNOWN, UNKNOWN, "ISSUER_DISBURSEMENT_MISSING"),
    ]
    tpatch = {row["field"]: row for row in patches if row["case_id"] == T}
    return [
        dict(case_id=T, field=field, prior_candidate=prior, prior_status=t["status"],
             prior_admission=t["admission"], new_documentary_observation=observation,
             observation_scope=scope, event_patch=tpatch[field]["new"],
             patch_status=tpatch[field]["status"], evidence_id=tpatch[field]["evidence_id"])
        for field, prior, observation, scope in definitions
    ]


def _remaining():
    return [
        dict(case_id=T, field="rate_usd / due_date / record_date", status=UNKNOWN,
             required="Датированная декларация AT&T или уведомление агента о сентябрьском "
                      "дивиденде по обыкновенным акциям T с номиналом и обеими датами",
             accounting_effect="Изменит параметры начисления на трех сохраненных ключах при подтвержденной связи события"),
        dict(case_id=T, field="ex_primary", status=UNKNOWN,
             required="Датированная запись NYSE или DTC с ex в основной юрисдикции и идентификацией выпуска",
             accounting_effect="Подтвердит границу права на основной площадке"),
        dict(case_id=FE, field="ex_primary", status=UNKNOWN,
             required="Датированная запись NYSE или DTC с ex для данной выплаты FirstEnergy",
             accounting_effect="Подтвердит, что граница 06.02 модели соответствует основной площадке"),
        dict(case_id=FE, field="calendar_rule / issuer_paid_date", status=UNKNOWN,
             required="Извещение платежного агента по конкретной выплате FE с применимым правилом "
                      "выходного и датой фактической отправки",
             accounting_effect="Уточнит календарь, отправка эмитента сама по себе не подтверждает деньги в книге"),
        dict(case_id=T, field="issuer_paid_date", status=UNKNOWN,
             required="Датированное сообщение эмитента или отметка платежного агента о распределении по этому событию",
             accounting_effect="Уточнит день отправки эмитентом"),
        *[
            dict(case_id=key, field="broker_credit_and_available_at", status=UNKNOWN,
                 required="Журнал брокера о кредите счета, его сумме, времени и доступности до подачи",
                 accounting_effect="Только эта стадия способна увеличить доступные деньги")
            for key in (FE, T)
        ],
    ]


def _usd(value):
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return format(exact, ".2f").replace(".", ",") + " USD"


def _summary(patches, state, candidate):
    return {
        "status": "PARTIAL",
        "scope": "US_RETROSPECTIVE_R120",
        "patch_rows": len(patches),
        "documented_fields": {key: [
            row["field"] for row in patches if row["case_id"] == key and row["status"] == "DOCUMENTED"
        ] for key in (FE, T)},
        "new_fields_previously_unknown": [
            {"case_id": row["case_id"], "field": row["field"], "new": row["new"]}
            for row in patches if row["status"] == "DOCUMENTED" and row["old"] == UNKNOWN
        ],
        "FE": {
            "strict_history": "STOP",
            "conditional_models": {row["model"]: row["conditional_state"] for row in state},
            "recognized_rights_usd": {row["model"]: row["nominal_receivable_usd"] for row in state},
            "cash_delta_by_model_usd": {row["model"]: row["cash_delta_from_terms_usd"] for row in state},
            "actual_broker_cash": UNKNOWN,
        },
        "T": {
            "quarter_rate_usd_per_common_share": next(
                row["new_documentary_observation"] for row in candidate if row["field"] == "rate_usd"
            ),
            "quarter_rate_scope": "QUARTER_ONLY",
            "event_terms": UNKNOWN,
            "candidate_status": "CANDIDATE_ONLY",
            "historical_availability_of_event_document": UNKNOWN,
            "applicable_r68_book_keys": 0,
            "r68_book_keys_in_scope": 3,
        },
        "market_execution": "STOP",
    }


def _section(sources, state, comparison):
    fe = {row["model"]: row for row in state}
    proof = {source["evidence_id"]: source["url"] for source in sources}
    t_rate, t_due = (next(row for row in comparison if row["field"] == field)
                     for field in ("rate_usd", "due_date"))
    actual = {model: _usd(fe[model]["nominal_receivable_usd"]) for model in fe}
    return f"""### Проверка исторических условий FE и T

FirstEnergy 08.11.2019 объявил дивиденд 0,39 USD на обыкновенную акцию с датой фиксации 07.02.2020 и плановым сроком 01.03.2020. Поправка добавляет в машиночитаемые поля дату фиксации и подтверждает уже известные ставку и срок. Датированный документ об ex на основной площадке остается необходимым для независимой проверки модельной даты 06.02. [Объявление FirstEnergy]({proof['FE_2019_11_08_RELEASE']})

При применении ставки к количеству до торгов в R43 H сохраняет требование {actual['H']} на {fe['H']['prior_shares']} акций, M {actual['M']} на {fe['M']['prior_shares']} акций. Ключ B при нулевом количестве остается в журнале с суммой {actual['B']}. Условное правило переносит открытое требование до доказательства погашения и дает 0 USD прироста доступной кассы в каждой книге. Строгий STOP перед 02.03.2020 сохранен. Плановый срок пришелся на воскресенье. Отчет эмитента сообщает о выплатах в I квартале, без даты отправки именно этой выплаты. Нужен датированный документ платежного агента о применимом переносе и фактической отправке, а для денег счета нужна отдельная запись брокера. [FirstEnergy Form 10-K, Note 11]({proof['FE_2020_10K']})

Для T старый кандидат содержит ставку {t_rate['prior_candidate'].replace('.', ',')} USD и плановый срок {t_due['prior_candidate']}. Форма AT&T за III квартал указывает {t_rate['new_documentary_observation'].replace('.', ',')} USD на обыкновенную акцию за квартал и подтверждает, что символ T на NYSE относится к обыкновенным акциям. Привилегированные серии зарегистрированы отдельно. Форма не связывает квартальное число с датой фиксации или конкретным сроком этого события. Для ключа 08.10.2020 ставка и срок остаются UNKNOWN. В патче для трех книг R68 эти два поля остаются заблокированы до датированной декларации AT&T или уведомления агента, привязанного к этому событию. Ex другой площадки не устанавливает ex NYSE. [AT&T Form 10-Q, титульная таблица и стр. 7]({proof['T_2020_Q3_10Q']})

Исправления применимы ретроспективно. Покупательная способность, фактическое зачисление и разрешение на рыночный расчет по этим сведениям не устанавливаются
"""


def main(repo, output):
    base = repo / "research/hq_reviews/r120/shared"
    sources = json.loads((Path(__file__).resolve().parent / "evidence.json").read_text(
        encoding="utf-8"
    ))["sources"]
    prior = _csv(base / "candidate.csv")
    patches = build_patches(_csv(base / "needs.csv"), prior, sources)
    state = apply_strict_fe(_csv(base / "strict_fe.csv"), patches)
    comparison = _compare(prior, sources, patches)
    summary = _summary(patches, state, comparison)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows, fields in (
        ("patches", patches, PATCH_FIELDS),
        ("sources", sources, SOURCE_FIELDS),
        ("strict_fe_applied", state, None),
        ("t_candidate_comparison", comparison, None),
        ("remaining", _remaining(), None),
    ):
        _write(output / f"{name}.csv", rows, fields)
    (output / "summary.json").write_text(
        json.dumps(summary, default=str, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(_section(sources, state, comparison), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
