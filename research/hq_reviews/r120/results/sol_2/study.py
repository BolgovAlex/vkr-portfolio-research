"""Применение дневного учета к раздельным проекциям R68 и R43."""

from fractions import Fraction

from api import CASE_IDS, exact, ledger, scheduled


SOURCE = "R68_SOURCE"
CANDIDATE = "R68_T_CANDIDATE"
NO_SETTLEMENTS = "R68_NO_SETTLEMENTS"
NO_SETTLEMENTS_CANDIDATE = "R68_NO_SETTLEMENTS_T_CANDIDATE"
MONEY_FIELDS = ("earned_micro", "paid_micro", "rights_micro")
CUTS = ("2020-02-28", "2020-03-02", "2020-10-30", "2020-11-02")


def key_right(row):
    return row["model"], row["issue"], row["origin"]


def key_day(row):
    return row["model"], row["date"]


def key_need(needs, symbol):
    selected = [row for row in needs if row["symbol"] == symbol]
    if len(selected) != 1:
        raise ValueError(f"Неоднозначный исходный ключ: {symbol}")
    row = selected[0]
    if CASE_IDS.get((row["issue"], row["origin"])) != f'{symbol}|{row["origin"]}':
        raise ValueError(f"Идентификатор не соответствует контракту: {symbol}")
    return row


def with_t_candidate(accruals, candidates, needs):
    need = key_need(needs, "T")
    if len(candidates) != 1:
        raise ValueError("Ожидался один изолированный кандидат T")
    candidate = candidates[0]
    if (candidate["symbol"], candidate["issue"], candidate["ex"]) != ("T", need["issue"], need["origin"]):
        raise ValueError("Кандидат относится к другому выпуску или событию")
    if (candidate["status"], candidate["admission"]) != ("CANDIDATE_ONLY", "NOT_GRANTED"):
        raise ValueError("Гипотеза T не может менять доказательный статус")
    rate = exact(candidate["gross_per_historical_share"])
    due = scheduled(candidate["scheduled_pay_date"])
    if rate is None or due is None:
        raise ValueError("У кандидата нет расчетной ставки или срока")
    copied, affected = [], []
    for row in accruals:
        new = dict(row)
        if (row["issue"], row["origin"]) == (need["issue"], need["origin"]):
            if (row["source_rate_usd_per_share"], row["source_due"]) != (need["source_rate_usd_per_share"], need["source_due"]):
                raise ValueError("Исходные условия T расходятся с описью")
            new.update(source_rate_usd_per_share=candidate["gross_per_historical_share"],
                       source_due=candidate["scheduled_pay_date"])
            affected.append(row["model"])
        copied.append(new)
    if sorted(affected) != ["B", "H", "M"]:
        raise ValueError("Ожидался один ключ T в каждой из трех книг")
    return copied, candidate


def strict_fe_result(strict_fe, needs):
    need = key_need(needs, "FE")
    rate = exact(need["source_rate_usd_per_share"])
    if rate is None:
        raise ValueError("В строгом сохраненном примере отсутствует номинальная ставка")
    accrue, sessions = [], []
    by_model = {}
    for row in strict_fe:
        model = row["model"]
        if (row["symbol"], row["origin"], row["planned_date"], row["first_decision_date"]) != (
                "FE", need["origin"], need["source_due"], "2020-03-02"):
            raise ValueError(f"Несогласованный строгий срез FE: {model}")
        prior, amount = exact(row["quantity_at_origin"]), exact(row["amount_usd"])
        if prior is None or amount is None or prior * rate != amount:
            raise ValueError(f"Несогласованный номинал строгого среза FE: {model}")
        accrue.append(dict(model=model, issue=need["issue"], origin=row["origin"], prior=row["quantity_at_origin"],
                           source_rate_usd_per_share=need["source_rate_usd_per_share"], source_due=row["planned_date"]))
        sessions.extend(dict(model=model, date=when) for when in (row["origin"], row["first_decision_date"], "2020-03-03"))
        by_model[model] = row
    result = []
    for row in ledger(accrue, [], sessions, []):
        if row["date"] == need["origin"]:
            continue
        model, state = row["model"], by_model[row["model"]]
        result.append(dict(
            **row, issue=need["issue"], origin=state["origin"], planned_date=state["planned_date"],
            original_status=state["decision_status"], quantity_at_origin=state["quantity_at_origin"],
            settlement_evidence="UNKNOWN", right_status="ZERO_RECORDED" if row["rights_micro"] == 0 else "OPEN_AWAITING_EVIDENCE",
        ))
    return result


def compare_reference(reference, ledgers):
    stored = {key_day(row): row for row in reference}
    if len(stored) != len(reference):
        raise ValueError("Дубликат контрольной даты")
    checks = []
    for mode in (SOURCE, CANDIDATE):
        days = ledgers[mode][0]
        if {key_day(row) for row in days} != set(stored):
            raise ValueError(f"Несогласованные контрольные даты: {mode}")
        for row in days:
            checked: dict[str, Fraction | str | None] = dict(mode=mode, model=row["model"], date=row["date"])
            for field in MONEY_FIELDS:
                expected, actual = exact(stored[key_day(row)][field]), row[field]
                if expected is None:
                    status = "REFERENCE_UNKNOWN"
                elif actual is None:
                    status = "ACCOUNT_UNKNOWN"
                else:
                    status = "MATCH" if actual == expected else "MISMATCH"
                checked.update({f"expected_{field}": expected, field: actual, f"{field}_status": status})
            checks.append(checked)
    return checks


def prefix_checks(accruals_by_mode, settlements, calendar, ledgers):
    checks = []
    for through in CUTS:
        sessions = [row for row in calendar if row["date"] <= through]
        dated_payments = [row for row in settlements if row["date"] <= through]
        for mode, accruals in accruals_by_mode.items():
            earned = [row for row in accruals if row["origin"] <= through]
            calculated = ledger(earned, dated_payments, sessions, [])
            for model in ("B", "H", "M"):
                observed = [row for row in calculated if row["model"] == model]
                complete = [row for row in ledgers[mode][0] if row["model"] == model and row["date"] <= through]
                checks.append(dict(mode=mode, model=model, through=through, dates=len(observed),
                                   withheld_payments=sum(row["model"] == model and row["date"] > through for row in settlements),
                                   status="MATCH" if observed == complete else "MISMATCH"))
    return checks


def right_rows(ledgers, candidate):
    original = {key_right(row): row for row in ledgers[SOURCE][1]}
    rows = []
    for mode, (_, rights, _) in ledgers.items():
        for row in rights:
            result = dict(mode=mode, **row)
            if mode in (CANDIDATE, NO_SETTLEMENTS_CANDIDATE) and row["case_id"] == f'T|{candidate["ex"]}':
                original_row = original[key_right(row)]
                result.update(source_rate=original_row["source_rate"], source_due=original_row["source_due"],
                              rate_status=candidate["status"], due_status=candidate["status"])
            rows.append(result)
    return rows


def daily_rows(ledgers):
    result = []
    for mode, (days, _, confirmed) in ledgers.items():
        for row, partial in zip(days, confirmed, strict=True):
            result.append(dict(mode=mode, **row, known_paid_micro=partial["known_paid_micro"],
                               known_rights_micro=partial["known_rights_micro"],
                               known_available_from_prior_micro=partial["known_available_from_prior_micro"]))
    return result


def single_event(ledgers, candidate, symbol):
    before = {key_right(row): row for row in ledgers[SOURCE][1] if row["case_id"].startswith(f"{symbol}|")}
    after = {key_right(row): row for row in ledgers[CANDIDATE][1]}
    no_record = {key_right(row): row for row in ledgers[NO_SETTLEMENTS_CANDIDATE][1]}
    result = []
    for key, chosen in sorted(before.items()):
        changed = after[key]
        result.append(dict(
            model=key[0], issue=key[1], origin=key[2], symbol=symbol, prior=chosen["prior"],
            source_rate=chosen["source_rate"], source_due=chosen["source_due"],
            effective_rate=changed["rate"], effective_due=changed["due"],
            terms_status=candidate["status"] if symbol == "T" else "SOURCE",
            admission=candidate["admission"] if symbol == "T" else "",
            ex_scope=candidate["ex_scope"] if symbol == "T" else "",
            source_accrued_micro=chosen["accrued_micro"], candidate_accrued_micro=changed["accrued_micro"],
            observed_payment_date=chosen["settlement_date"], observed_paid_micro=chosen["observed_paid_micro"],
            source_posted_micro=chosen["posted_micro"], candidate_posted_micro=changed["posted_micro"],
            source_status=chosen["status"], candidate_status=changed["status"],
            source_available_date=chosen["available_date"], candidate_available_date=changed["available_date"],
            remaining_without_settlement_micro=no_record[key]["remaining_micro"],
        ))
    return result
