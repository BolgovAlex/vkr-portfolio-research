"""Денежное основание, условия календаря и происхождение свидетельств R88."""

from decimal import Decimal, InvalidOperation
from fractions import Fraction


from settlement import KEY, OUTSIDE, UNKNOWN, InvalidInput, iso, require, row_key


GROUPS = {"acceptance", "audit", "issuer", "terms"}
R86_EVENT_STATUS = "payment_outside_development"
ABS_TOLERANCE = Fraction("0.00051")
REL_TOLERANCE = Fraction("0.0005")


def tolerance(rate):
    return max(ABS_TOLERANCE, REL_TOLERANCE * rate)


def number(value, key):
    if value == "":
        return None
    require(isinstance(value, str), key, "INVALID_NUMERIC_FIELD")
    try:
        value = Decimal(value)
    except InvalidOperation:
        raise InvalidInput(key, "INVALID_NUMERIC_FIELD") from None
    require(value.is_finite(), key, "INVALID_NUMERIC_FIELD")
    return Fraction(value)


def document_rate(row):
    if row["group"] == "acceptance" or row["unit_field"] != "USD":
        return None
    return number(row["amount_usd"], "/".join(row_key(row)))


def _signed_cusip(value):
    cusip = value.removeprefix("CUSIP.")
    if len(cusip) == 9 and cusip.isascii() and cusip.isalnum() and cusip == cusip.upper():
        return f"CUSIP.{cusip}"
    return ""


def _identity(rows, security_id):
    claims = {_signed_cusip(row[name]) for row in rows for name in ("source_id", "legal_id")}
    claims.discard("")
    if claims - {security_id}:
        return "CUSIP_CONFLICT"
    if claims:
        return "CUSIP_MATCH"
    return "SYMBOL_ONLY" if rows else UNKNOWN


def _paired_issuer(rows, hard):
    audit = [row for row in rows if row["group"] == "audit"]
    issuer = [row for row in rows if row["group"] == "issuer"]
    if {r["source_url"] for r in audit} - {r["source_url"] for r in issuer}:
        hard.add("AUDIT_WITHOUT_ISSUER_ROW")
    rated = []
    paired = []
    for row in issuer:
        same = [w for w in audit if w["source_url"] and w["source_url"] == row["source_url"]]
        rate = document_rate(row)
        if not same:
            hard.add("ISSUER_AUDIT_MISSING")
            continue
        if not rate or rate < 0 or any(
            w["usable"] != "True" or not w["amount_basis"] or document_rate(w) != rate
            or any(w[name] != row[name] for name in ("record", "pay", "announced"))
            for w in same
        ):
            hard.add("ISSUER_AUDIT_UNUSABLE_OR_CONFLICT")
            continue
        rated.append(row)
        paired.extend(same)
    return rated, paired


def _unique_date(rows, field, year, hard):
    values = set()
    for row in rows:
        value = row[field]
        if not value:
            continue
        if value == OUTSIDE:
            values.add(OUTSIDE)
            continue
        parsed = iso(value, "/".join(row_key(row)))
        values.add(OUTSIDE if parsed.year > int(year) else value)
    if len(values) > 1:
        hard.add(f"{field.upper()}_CONFLICT")
        return ""
    return next(iter(values), "")


def _ex_basis(audits, selected, hints):
    if any(row["ex_evidence"] == "source_explicit" for row in audits):
        return "ISSUER_EXPLICIT"
    if any(row["evidence_grade"].startswith("exchange_cash_ex_") for row in selected):
        return "EXCHANGE_EXPLICIT"
    if selected:
        return "RECORD_T2_IMPLIED"
    if any("explicit ex-date" in row["evidence_grade"] for row in hints):
        return "ISSUER_EXPLICIT_HINT"
    if hints:
        return "RECORD_T2_HINT"
    return UNKNOWN


def _prior_rate(priority):
    key = row_key(priority)
    rate = number(priority["rate_usd"], "/".join(key))
    if rate is not None:
        require(rate > 0 and priority["event_status"] == R86_EVENT_STATUS
                and priority["price_status"] == "CASH_ONLY", key, "R86_RATE_NOT_CONDITIONAL")
    return rate


def _money_units(prior, rated, audits):
    if prior is not None:
        return "R86_CONDITIONAL"
    if audits:
        options = {r["amount_basis"] for r in audits}
        return next(iter(options)) if len(options) == 1 and "" not in options else UNKNOWN
    if rated:
        return "ISSUER_TERMS_NOMINAL_COMMON_USD"
    return UNKNOWN


def reconstruct(priority, dated_rows, calendar):
    """Выбрать условный номинал по ключу с раздельной календарной проверкой."""
    key = row_key(priority)
    year, signal, day, sid = key
    require(year == calendar.year and calendar.signal_for(day) == signal, key, "SIGNAL_CALENDAR_MISMATCH")
    require(all(row_key(row) == key and row["group"] in GROUPS for row in dated_rows),
            key, "TERM_KEY_OR_GROUP_MISMATCH")
    rows = sorted(dated_rows, key=lambda row: (row["group"], row["table"], int(row["line"])))
    hard = set()
    identity = _identity(rows, sid)
    if identity == "CUSIP_CONFLICT":
        hard.add("DATED_CUSIP_CONFLICT")

    rated, audits = _paired_issuer(rows, hard)
    hints = [row for row in rows if row["group"] == "acceptance"]
    issuer_terms = [row for row in rows if row["group"] == "terms"
                    and row["evidence_grade"].startswith("issuer_")]
    exchange_terms = [row for row in rows if row["group"] == "terms"
                      and row["evidence_grade"].startswith("exchange_")]
    for row in issuer_terms:
        term = document_rate(row)
        if term is None:
            continue
        if term <= 0 or not row["source_url"]:
            hard.add("ISSUER_TERM_UNUSABLE")
            continue
        rated.append(row)
    issuer_values = {document_rate(row) for row in rated}
    if len(issuer_values) > 1:
        hard.add("ISSUER_AMOUNT_CONFLICT")
    issuer_rate = next(iter(issuer_values)) if len(issuer_values) == 1 else None
    prior = _prior_rate(priority)
    exchange_values = {val for row in exchange_terms if (val := document_rate(row)) is not None}
    if len(exchange_values) > 1:
        hard.add("EXCHANGE_AMOUNT_CONFLICT")
    exchange_rate = next(iter(exchange_values)) if len(exchange_values) == 1 else None
    conflict_with_r86 = prior is not None and any(
        rate != prior for rate in issuer_values | exchange_values
    )
    terms = [*rated, *(exchange_terms if prior is not None else [])]
    date_rows = terms or hints
    record = _unique_date(date_rows, "record", year, hard)
    pay = _unique_date(date_rows, "pay", year, hard)
    announced = _unique_date(terms, "announced", year, hard)
    if prior is not None:
        if pay and pay != OUTSIDE:
            hard.add("PAYMENT_CONFLICT_WITH_R86_OUTSIDE")
        elif not pay and "PAY_CONFLICT" not in hard:
            pay = OUTSIDE
    if pay and pay != OUTSIDE and pay < day:
        hard.add("PAYMENT_BEFORE_EVENT")
    basis = _ex_basis(audits, terms, hints)
    calendar_result = calendar.check(day, record)
    if calendar_result["calendar_match"] == "CONFLICT":
        hard.add("DATED_EVENT_DIFFERS_FROM_REGULAR_T2")

    original_rows = audits or rated or (exchange_terms if prior is not None else [])
    original_values = set()
    for row in original_rows:
        if row["group"] == "audit":
            amount = number(row["source_amount_usd"], "/".join(key))
        else:
            amount = document_rate(row)
        if amount is not None:
            original_values.add(amount)
    source_amount_usd = next(iter(original_values)) if len(original_values) == 1 else None
    source_labels = sorted({row["source_amount_basis"] for row in audits if row["source_amount_basis"]})
    if not source_labels and source_amount_usd is not None:
        source_labels = ["ISSUER_TERMS_NOMINAL_COMMON_USD" if rated else "EXCHANGE_SNAPSHOT_USD"]

    nominal = prior if prior is not None else issuer_rate
    evidence_pending = []
    if not nominal:
        evidence_pending.append("NO_DATED_TERMS" if not rows else "USD_NOMINAL_NOT_ADMITTED")
    if conflict_with_r86:
        evidence_pending.append("R86_AND_NEW_RATE_DIFFER")
    if not record:
        evidence_pending.append("RECORD_MISSING")
    if not pay:
        evidence_pending.append("PAYMENT_PLAN_MISSING")
    if calendar_result["calendar_match"] == UNKNOWN:
        evidence_pending.append("REGULAR_T2_UNVERIFIED")
    status = "STOP" if hard else (UNKNOWN if evidence_pending else "CONDITIONAL")
    if hard or conflict_with_r86:
        nominal = None

    references = sorted({r["source_url"] for r in rows if r["source_url"]})
    nominal_docs = sorted({r["source_url"] for r in rated if r["source_url"]})
    return {
        **dict(zip(KEY, key, strict=True)),
        "model_rate_usd": nominal, "record": record, "pay": pay, "ex_basis": basis,
        "first_late_trade": calendar_result["first_late_trade"],
        "calendar_match": calendar_result["calendar_match"], "identity": identity, "status": status,
        "r86_rate_usd": prior, "issuer_model_rate_usd": issuer_rate, "exchange_snapshot_rate_usd": exchange_rate,
        "exchange_r86_within_r87_tolerance": int(abs(exchange_rate - prior) <= tolerance(prior))
        if exchange_rate is not None and prior is not None else None,
        "amount_basis": _money_units(prior, rated, audits), "source_amount_usd": source_amount_usd,
        "source_amount_basis": "|".join(source_labels) or UNKNOWN,
        "source_amount_unit": "USD" if source_amount_usd is not None else UNKNOWN,
        "nominal_unit": "USD_PER_COMMON_SHARE" if nominal is not None else UNKNOWN, "announced": announced,
        "payment_basis": "MODEL_TERMS" if terms or prior is not None else ("HINT_ONLY" if hints else UNKNOWN),
        "payment_scope": OUTSIDE if pay == OUTSIDE else ("IN_WINDOW" if pay else UNKNOWN),
        "terms_rows": len(rows), "document_urls": len(references), "issuer_amount_documents": len(nominal_docs),
        "issuer_amount_origin_groups": int(bool(nominal_docs)),
        "paired_audit_rows": len(audits),
        "evidence_grades": "|".join(sorted({r["evidence_grade"] for r in (audits + terms + hints)})),
        "source_ids": "|".join(sorted({r["source_id"] for r in rows if r["source_id"]})),
        "legal_ids": "|".join(sorted({r["legal_id"] for r in rows if r["legal_id"]})),
        "bibliographic_urls": "|".join(references),
        "hint_raw_values": "|".join(sorted({r["raw_value"] for r in hints if r["raw_value"]})),
        "tax_character": "NON_DIVIDEND_DISTRIBUTION_INDICATED"
        if any("non-dividend distribution" in row["evidence_grade"] for row in hints) else UNKNOWN,
        "observed_conflicts": "|".join(sorted(hard)), "unresolved": "|".join(evidence_pending),
        "publication_as_of_signal": UNKNOWN, "actual_payment_date": UNKNOWN, "actual_cash_availability": UNKNOWN,
        "calendar": calendar_result,
    }


def units_comparison(ledger, old_event, old_link, priority):
    """Сравнение номинала с точными проекциями R87, в USD и процентах."""
    key = row_key(ledger)
    require(all(row_key(row) == key for row in (old_event, old_link, priority)), key, "UNIT_COMPARISON_KEY")
    path = "/".join(key)
    raw = number(old_event["provider_amount"], path)
    secondary = number(old_event["independent_amount"], path)
    scale = number(old_link["scale"], path)
    scaled = raw * scale if raw is not None and scale is not None and scale > 0 else None
    nominal = ledger["model_rate_usd"]

    def impact(label, rate):
        delta = rate - nominal if rate is not None and nominal is not None else None
        return {
            f"{label}_rate_usd": rate,
            f"{label}_right_100_usd": 100 * rate if rate is not None else None,
            f"{label}_minus_nominal_100_usd": 100 * delta if delta is not None else None,
            f"{label}_error_pct_of_nominal": 100 * delta / nominal if delta is not None else None,
        }

    def check(left, right):
        if left is None or right is None:
            return UNKNOWN
        within = abs(left - right) <= tolerance(right)
        return "MATCH" if within else "CONFLICT"

    raw_agreement = check(raw, secondary)
    scaled_agreement = check(scaled, secondary)
    nominal_agreement = check(scaled, nominal)
    if nominal is None or secondary is None or raw_agreement == UNKNOWN:
        raw_screen = "UNVALIDATED_AGREEMENT" if raw_agreement == "MATCH" else UNKNOWN
    elif raw_agreement == "MATCH":
        raw_screen = "ACCEPTS_NOMINAL" if secondary == nominal else "ACCEPTS_NONNOMINAL"
    else:
        raw_screen = "REJECTS_NOMINAL_REFERENCE" if secondary == nominal else "REJECTS_NONNOMINAL"

    p0, p = (number(priority[field], path) for field in ("prev_cents", "candidate_cents"))
    price_delta = p - p0 if p is not None and p0 is not None else None
    return {
        **dict(zip(KEY, key, strict=True)), "model_rate_usd": nominal,
        "model_right_100_usd": nominal * 100 if nominal is not None else None,
        "r87_scale_as_projected": old_link["scale"],
        "r87_scaled_rate_exact": f"{scaled.numerator}/{scaled.denominator}" if scaled is not None else "",
        **impact("provider_raw", raw), **impact("independent", secondary), **impact("provider_scaled", scaled),
        "r87_raw_agreement": raw_agreement, "r87_scaled_agreement": scaled_agreement,
        "scaled_vs_model_tolerance": nominal_agreement, "raw_agreement_screen": raw_screen,
        "r87_scaled_screen_of_nominal_reference": "REJECTS_NOMINAL_REFERENCE"
        if nominal is not None and nominal == secondary and scaled_agreement == "CONFLICT"
        else ("MATCH" if scaled_agreement == "MATCH" else UNKNOWN),
        "candidate_cents": p, "prev_cents": p0, "candidate_stock_delta_on_100_usd": price_delta,
        "candidate_plus_model_right_100_change_usd": price_delta + 100 * nominal
        if price_delta is not None and nominal is not None else None,
        "candidate_plus_secondary_right_100_change_usd": price_delta + 100 * secondary
        if price_delta is not None and secondary is not None else None,
        "actual_receipt_usd": None, "actual_state": UNKNOWN,
    }
