"""Дневные срезы документального учета T на входах R121"""

import csv
import importlib.util
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(HERE))

from api import (
    ISSUE, ORIGIN, PATCH_COLUMNS, SOURCE_COLUMNS, T, UNKNOWN,
    accepted_releases, terms,
)


MODELS = ("H", "B", "M")
BEFORE = "2020-10-07"
OCT_CLOSE = "2020-10-30"
ARCHIVE_POST = "2020-11-02"
NEXT_SESSION = "2020-11-03"
NOV_CLOSE = "2020-11-30"
END = "2020-12-30"
CUTS = (BEFORE, ORIGIN, OCT_CLOSE, ARCHIVE_POST, NEXT_SESSION, NOV_CLOSE, END)
FLOW_FIELDS = ("known_earned_micro", "known_paid_micro", "known_rights_micro",
               "rights_unknown", "cash_unknown")


def income_module():
    path = HERE.parents[1] / "income.py"
    spec = importlib.util.spec_from_file_location("r121_income", path)
    income = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(income)
    return income


def _csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def load_inputs(repo):
    shared = repo / "research/hq_reviews/r121/shared"
    return {name: _csv(shared / f"{name}.csv") for name in (
        "calendar", "accruals", "settlements", "events_t", "patches"
    )}


def _t_key(rows):
    found = [row for row in rows if row["issue"] == ISSUE and row["origin"] == ORIGIN]
    if len(found) > 1:
        raise ValueError(f"DUPLICATE_T_KEY: {ORIGIN}/{ISSUE}")
    return found[0] if found else None


def projection(income, inputs, model, asof, patches):
    """Передает общей функции только одну книгу и только строки на дату среза"""
    if model not in MODELS:
        raise ValueError(f"INVALID_R121_BOOK: {model}")
    calendar = [row for row in inputs["calendar"] if row["model"] == model and row["date"] <= asof]
    if not any(row["date"] == asof for row in calendar):
        raise ValueError(f"R121_ASOF_NOT_IN_BOOK: {model}/{asof}")

    accrued = [row for row in inputs["accruals"] if row["model"] == model and row["origin"] <= asof]
    settlements = [row for row in inputs["settlements"]
                   if row["model"] == model and row["date"] <= asof]
    if asof >= ORIGIN:
        event = _t_key(accrued)
        lots = [row for row in inputs["events_t"]
                if (row["model"], row["date"], row["issue"]) == (model, ORIGIN, ISSUE)]
        if event is None or len(lots) != 1 or event["prior"] != lots[0]["prior"]:
            raise ValueError(f"T_ORIGIN_POSITION_INCONSISTENT: {model}/{ORIGIN}/{ISSUE}")

    flows, keys = income.documented(calendar, accrued, settlements, patches)
    return flows, _t_key(keys)


def _snapshot(flow, key, revision):
    if key is None:
        return dict(
            version=revision, **flow, issue=ISSUE, origin=ORIGIN, prior_shares="",
            t_rate="", t_due="", t_status="BEFORE_RIGHT", t_accrued_micro="",
            t_remaining_micro="", archive_settlement_date="", archive_settlement_micro="",
            t_posted_micro="", t_available_date="", t_known_available_micro=0,
        )
    available = key["available_date"]
    posted = key["posted_micro"]
    usable = posted if available and available <= flow["date"] else 0
    return dict(
        version=revision, **flow, issue=key["issue"], origin=key["origin"], prior_shares=key["prior"],
        t_rate=key["rate"], t_due=key["due"], t_status=key["status"],
        t_accrued_micro=key["accrued_micro"], t_remaining_micro=key["remaining_micro"],
        archive_settlement_date=key["settlement_date"] or "",
        archive_settlement_micro=(key["observed_paid_micro"] if key["settlement_date"] else ""),
        t_posted_micro=posted if key["settlement_date"] else "",
        t_available_date=available, t_known_available_micro=usable,
    )


def compare(income, inputs, after):
    """Сравнивает все даты, а ключ T проверяет из отдельных префиксов"""
    previous = inputs["patches"]
    snapshots, comparisons = [], []
    for model in MODELS:
        for asof in CUTS:
            before_flows, before_t = projection(income, inputs, model, asof, previous)
            after_flows, after_t = projection(income, inputs, model, asof, after)
            snapshots.extend((
                _snapshot(before_flows[-1], before_t, "BEFORE"),
                _snapshot(after_flows[-1], after_t, "AFTER"),
            ))
            if asof == END:
                for old, new in zip(before_flows, after_flows, strict=True):
                    if (old["model"], old["date"]) != (new["model"], new["date"]):
                        raise ValueError(f"BOOK_FLOW_COMPARISON_KEY_CHANGED: {model}")
                    comparisons.append(dict(
                        model=model, date=old["date"],
                        **{f"before_{field}": old[field] for field in FLOW_FIELDS},
                        **{f"after_{field}": new[field] for field in FLOW_FIELDS},
                        changed=any(old[field] != new[field] for field in FLOW_FIELDS),
                    ))
    return snapshots, comparisons


def _write(path, rows, fields=None):
    columns = fields if fields is not None else list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: UNKNOWN if row[key] is None else row[key] for key in columns})


def _summary(snapshots, comparisons, previous, after, sources):
    before_patches = {(row["case_id"], row["field"]): row for row in previous}
    documented_changes = [
        row["field"] for row in after if row["case_id"] == T
        and before_patches[T, row["field"]] != row and row["status"] == "DOCUMENTED"
    ]
    after_rows = [r for r in snapshots if r["version"] == "AFTER"]
    documented_terms = {row["field"] for row in after if row["case_id"] == T
                        and row["status"] == "DOCUMENTED"}
    return {
        "status": "DOCUMENTED" if {"rate_usd", "due_date", "record_date"} <= documented_terms else UNKNOWN,
        "scope": "US_R68_RETROSPECTIVE_DOCUMENTED_INCOME",
        "case_id": T,
        "new_wire_releases": len(sources),
        "documented_changed_fields": documented_changes,
        "book_days": len(comparisons),
        "changed_book_days": sum(row["changed"] for row in comparisons),
        "model_pre_trade_shares": {r["model"]: r["prior_shares"] for r in after_rows if r["date"] == ORIGIN},
        "archived_settlement_micro": {r["model"]: r["archive_settlement_micro"] for r in after_rows
                                      if r["date"] == ARCHIVE_POST},
        "known_t_available_following_session_micro": {
            r["model"]: r["t_known_available_micro"] for r in after_rows if r["date"] == NEXT_SESSION
        },
        "primary_exchange_ex": UNKNOWN,
        "actual_broker_credit_and_cash": UNKNOWN,
        "market_execution": "STOP",
    }


def _amount(micro):
    if micro in (None, ""):
        return UNKNOWN
    amount = Fraction(micro, 1_000_000)
    return format(Decimal(amount.numerator) / Decimal(amount.denominator), ",.4f").replace(
        ",", " "
    ).replace(".", ",").rstrip("0").rstrip(",")


def _section(snapshots, summary, sources):
    idx = {(row["version"], row["model"], row["date"]): row for row in snapshots}
    evidence = (
        "Условия из датированного релиза применены ретроспективно. "
        f"[Первичная публикация AT&T]({sources[0]['url']})"
        if sources else
        "Три адресных запроса по сентябрю и октябрю 2020 не дали полного допустимого релиза AT&T "
        "по обыкновенным акциям T. Ставка, календарный срок и дата фиксации остались UNKNOWN. "
        "Пять полей события сохранены в прежней версии"
    )

    def grouped(day, field, money=False):
        values = (idx["AFTER", model, day][field] for model in MODELS)
        return " / ".join(_amount(value) if money else str(value) for value in values)

    has_documented_amounts = all(
        idx["AFTER", model, ORIGIN]["t_accrued_micro"] is not None for model in MODELS
    )
    right_text = (
        f"В документальной версии право T составляет {grouped(ORIGIN, 't_accrued_micro', True)} USD."
        if has_documented_amounts else
        "В документальной версии сумма права по T остается UNKNOWN."
    )
    paid_text = (
        f"Проводка по T в документальной версии составляет {grouped(ARCHIVE_POST, 't_posted_micro', True)} USD."
        if has_documented_amounts else
        "В документальной версии проводка по самому T остается UNKNOWN."
    )
    table = "\n".join(
        f"| {r['date']} | {r['model']} | {_amount(r['known_rights_micro'])} | "
        f"{'UNKNOWN' if r['rights_unknown'] else 'Полное'} | "
        f"{'UNKNOWN' if r['cash_unknown'] else 'Нет по дивидендам'} |"
        for r in snapshots if r["version"] == "AFTER" and r["date"] in (OCT_CLOSE, NOV_CLOSE)
    )
    return f"""### Проверка поступлений по T в сохраненном расчете R68

{evidence}

На модельной дате 08.10.2020 входящий остаток T в книгах H / B / M составляет {grouped(ORIGIN, 'prior_shares')} акций. {right_text} Известные начисления по другим ключам сохраняются. В срезе по 30.10 строки погашения 02.11 еще отсутствуют

В архивной записи от 02.11 суммы по T составляют {grouped(ARCHIVE_POST, 'archive_settlement_micro', True)} USD для H / B / M. {paid_text} На следующей сессии 03.11 известный вклад T в доступные деньги равен {grouped(NEXT_SESSION, 't_known_available_micro', True)} USD. Неизвестный остаток права и возможная выплата связаны с одним ключом. Сумму из записи погашения нельзя использовать для восстановления ставки

| Срез по закрытию | Книга | Известные требования, USD | Полное право | Неопределенность кассы из выплат |
|---|---|---:|---|---|
{table}

До и после применения патча сверены {summary['book_days']} дат книг, изменившихся дат {summary['changed_book_days']}. Каждая дата среза рассчитана отдельно без передачи записей позднее этой даты. Ставка применяется к числу акций до торгов. Если появится подходящий документ, проведение суммы все равно потребует отдельной записи погашения. Деньги из такой записи поступают на закрытии и становятся доступны в рамках модели только на следующей сессии. Ex основной площадки, фактическое зачисление и реальная расходуемость остаются UNKNOWN. Рыночный расчет STOP
"""


def main(repo, output):
    inputs = load_inputs(repo)
    evidence = json.loads((HERE / "evidence.json").read_text(encoding="utf-8"))
    after = terms(inputs["patches"], evidence)
    sources = accepted_releases(evidence)
    if sources:
        prior_urls = {row["url"] for row in _csv(
            repo / "research/hq_reviews/r121/shared/prior_requests.csv"
        )}
        if any(source["url"] in prior_urls for source in sources):
            raise ValueError("R121_RELEASE_REPEATS_R120_ADDRESS")
    snapshots, comparisons = compare(income_module(), inputs, after)
    summary = _summary(snapshots, comparisons, inputs["patches"], after, sources)

    output.mkdir(parents=True, exist_ok=True)
    for name, rows, fields in (
        ("patches", after, PATCH_COLUMNS), ("sources", sources, SOURCE_COLUMNS),
        ("t_snapshots", snapshots, None), ("income_flows", comparisons, None),
    ):
        _write(output / f"{name}.csv", rows, fields)
    (output / "summary.json").write_text(
        json.dumps(summary, default=str, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(_section(snapshots, summary, sources), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
