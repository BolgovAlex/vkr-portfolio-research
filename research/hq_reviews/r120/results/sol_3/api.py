"""Датированные правки по двум разрешенным выпускам и локальный переход FE"""

from datetime import date, datetime
from fractions import Fraction


UNKNOWN = "UNKNOWN"
FE = "FE|2020-02-06"
T = "T|2020-10-08"
CASES = {
    FE: ("157", "FirstEnergy Corp."),
    T: ("3", "AT&T Inc."),
}
FIELDS = {
    "rate_usd": "USD_per_historical_share",
    "due_date": "date",
    "record_date": "date",
    "ex_primary": "date",
    "issuer_paid_date": "date",
}
SOURCE_FIELDS = ("evidence_id", "case_id", "url", "document_date", "locator", "fact", "sha256")
PATCH_FIELDS = ("case_id", "field", "old", "new", "unit", "status", "evidence_id", "known_at", "scope")
SOURCE_KEYS = {
    "FE_2019_11_08_RELEASE": (
        FE, "EVENT_DECLARATION", "2019-11-08",
        "https://investors.firstenergycorp.com/investor-materials/news-releases/news-details/2019/"
        "FirstEnergy-Provides-Financial-Outlook-Information-for-Investors/default.aspx",
    ),
    "FE_2020_10K": (
        FE, "PERIOD_REPORT", "2021-02-18",
        "https://www.sec.gov/Archives/edgar/data/1031296/000103129621000020/fe-20201231.htm",
    ),
    "T_2020_Q3_10Q": (
        T, "PERIOD_REPORT", "2020-11-05",
        "https://www.sec.gov/Archives/edgar/data/732717/000073271720000056/t-20200930.htm",
    ),
    "T_2020_10K": (
        T, "PERIOD_REPORT", "2021-02-25",
        "https://www.sec.gov/Archives/edgar/data/732717/000073271721000012/t-20201231.htm",
    ),
}
FALLBACK_SOURCE = {FE: "FE_2020_10K", T: "T_2020_Q3_10Q"}
# Три поля из объявления FE и ставка за отчетный период из формы T
FE_DECLARED = {"rate_usd": "0.39", "due_date": "2020-03-01", "record_date": "2020-02-07"}
T_QUARTER_RATE = Fraction(13, 25)
ALLOWED_DOCUMENT_FIELDS = {"EVENT_DECLARATION": {"rate_usd", "due_date", "record_date"},
                           "PERIOD_REPORT": set()}


def _day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value or not date(2019, 1, 1) <= parsed <= date(2021, 12, 31):
        raise ValueError(f"INVALID_R120_DATE: {value!r}")
    return parsed


def _rate(value):
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError) as exc:
        raise ValueError(f"INVALID_R120_AMOUNT: {value!r}") from exc
    if result < 0:
        raise ValueError(f"NEGATIVE_R120_AMOUNT: {value!r}")
    return result


def _case_id(symbol, origin):
    _day(origin)
    key = f"{symbol}|{origin}"
    if key not in CASES:
        raise ValueError(f"UNRECOGNIZED_R120_KEY: {key}")
    return key


def _value(field, value):
    if not isinstance(value, str) or not value:
        raise ValueError(f"INVALID_PATCH_VALUE: {field}")
    if value == UNKNOWN:
        return None
    return _rate(value) if field == "rate_usd" else _day(value)


def _needs_index(needs):
    cases = {}
    for row in needs:
        key = _case_id(row["symbol"], row["origin"])
        if row["issue"] != CASES[key][0] or key in cases:
            raise ValueError(f"WRONG_OR_DUPLICATED_NEED: {key}")
        cases[key] = row
    if cases.keys() != CASES.keys():
        raise ValueError("MISSING_R120_CASE")
    return cases


def _check_candidate(candidate):
    if len(candidate) != 1:
        raise ValueError("UNEXPECTED_CANDIDATE_COUNT")
    row = candidate[0]
    if (_case_id(row["symbol"], row["ex"]), row["issue"]) != (T, CASES[T][0]):
        raise ValueError("CANDIDATE_KEY_MISMATCH")
    if (row["status"], row["admission"], row["ex_scope"]) != (
        "CANDIDATE_ONLY", "NOT_GRANTED", "OTHER_VENUE_SAME_ISIN"
    ):
        raise ValueError("CANDIDATE_STATUS_CHANGED")
    _rate(row["gross_per_historical_share"])
    _day(row["scheduled_pay_date"])


def _validated_sources(sources):
    indexed = {}
    for source in sources:
        name = source["evidence_id"]
        key = source["case_id"]
        declared = source["kind"]
        document_date = source["document_date"]
        if name in indexed or (key, declared, document_date, source["url"]) != SOURCE_KEYS.get(name):
            raise ValueError(f"SOURCE_BINDING_MISMATCH: {name}")
        if (source["issue"], source["issuer"]) != CASES[key] or (
            source["instrument"], source["market"]
        ) != ("COMMON", "NYSE"):
            raise ValueError(f"SOURCE_INSTRUMENT_MISMATCH: {name}")
        _day(document_date)
        expected_time = "2019-11-08T16:30:00-05:00" if name == "FE_2019_11_08_RELEASE" else UNKNOWN
        if source["known_at"] != expected_time:
            raise ValueError(f"SOURCE_PUBLICATION_TIME_CHANGED: {name}")
        if source["known_at"] != UNKNOWN:
            timestamp = datetime.fromisoformat(source["known_at"])
            if timestamp.utcoffset() is None or timestamp.date().isoformat() != document_date:
                raise ValueError(f"INVALID_PUBLICATION_TIME: {name}")
        if source["sha256"] != UNKNOWN and (
            len(source["sha256"]) != 64 or set(source["sha256"]) - set("0123456789abcdef")
        ):
            raise ValueError(f"INVALID_DIGEST: {name}")
        fields = source["fields"]
        if not isinstance(fields, dict) or set(fields) != ALLOWED_DOCUMENT_FIELDS[declared]:
            raise ValueError(f"SOURCE_FIELD_NOT_PROVEN: {name}")
        if (name == "FE_2019_11_08_RELEASE" and fields != FE_DECLARED) or (
            name == "T_2020_Q3_10Q" and _rate(source.get("period_rate_usd")) != T_QUARTER_RATE
        ):
            raise ValueError(f"SOURCE_FACT_CHANGED: {name}")
        values = {field: _value(field, val) for field, val in fields.items()}
        if declared == "EVENT_DECLARATION":
            origin = _day(key.split("|")[1])
            rday, due = values["record_date"], values["due_date"]
            if rday is None or due is None or values["rate_usd"] is None or not (
                _day(document_date) <= origin <= rday <= due
            ):
                raise ValueError(f"EVENT_DATES_OR_AMOUNT_MISMATCH: {name}")
        indexed[name] = source
    if indexed.keys() != SOURCE_KEYS.keys():
        raise ValueError("MISSING_VERIFIED_SOURCE")
    return indexed


def build_patches(needs, candidate, sources):
    """Пишет только доказательство конкретного поля по точному ключу"""
    cases = _needs_index(needs)
    _check_candidate(candidate)
    docs = _validated_sources(sources)
    result = []
    for key, row in sorted(cases.items()):
        before = {
            "rate_usd": row["source_rate_usd_per_share"] or UNKNOWN,
            "due_date": row["source_due"] or UNKNOWN,
        }
        for field, unit in FIELDS.items():
            old = before.get(field, UNKNOWN)
            options = [source for source in docs.values()
                       if source["case_id"] == key and field in source["fields"]]
            source = options[0] if options else docs[FALLBACK_SOURCE[key]]
            new = source["fields"].get(field, UNKNOWN)
            old_value, new_value = _value(field, old), _value(field, new)
            conflict = any(_value(field, doc["fields"][field]) != new_value for doc in options)
            if old_value is not None and new_value is not None and old_value != new_value:
                conflict = True
            status = "CONFLICT" if conflict else "DOCUMENTED" if options else UNKNOWN
            result.append(dict(
                case_id=key, field=field, old=old, new=new if status == "DOCUMENTED" else UNKNOWN,
                unit=unit, status=status, evidence_id=source["evidence_id"],
                known_at=source["known_at"] if status == "DOCUMENTED" else UNKNOWN,
                scope="RETROSPECTIVE",
            ))
    return result


def _documented_for_case(patches, key):
    values = {}
    seen = set()
    for row in patches:
        if row["case_id"] != key:
            continue
        field = row["field"]
        status = row["status"]
        if field in seen or FIELDS.get(field) != row["unit"] or field not in FIELDS:
            raise ValueError(f"DUPLICATE_OR_INVALID_PATCH_FIELD: {key}/{field}")
        seen.add(field)
        if status == "DOCUMENTED":
            source = SOURCE_KEYS.get(row["evidence_id"])
            if (
                source is None or source[0] != key or field not in ALLOWED_DOCUMENT_FIELDS[source[1]]
                or row["scope"] != "RETROSPECTIVE"
            ):
                raise ValueError(f"UNTRUSTED_PATCH_EVIDENCE: {key}/{field}")
            value = _value(field, row["new"])
            if value is None:
                raise ValueError(f"DOCUMENTED_VALUE_UNKNOWN: {key}/{field}")
            if row["evidence_id"] == "FE_2019_11_08_RELEASE" and (
                value != _value(field, FE_DECLARED[field])
            ):
                raise ValueError(f"PATCH_VALUE_MISMATCH: {key}/{field}")
            values[field] = value
        elif status not in (UNKNOWN, "CONFLICT") or row["new"] != UNKNOWN:
            raise ValueError(f"INVALID_PATCH_STATUS: {key}/{field}")
    return values


def apply_strict_fe(strict_rows, patches):
    """Сохраняет номинал отдельно от кассы, не переносит платеж из R68"""
    terms = _documented_for_case(patches, FE)
    rate = terms.get("rate_usd")
    due = terms.get("due_date")
    date_of_record = terms.get("record_date")
    result = []
    seen = set()
    for row in strict_rows:
        key = _case_id(row["symbol"], row["origin"])
        model = row["model"]
        if key != FE or model not in ("H", "B", "M") or model in seen:
            raise ValueError("INVALID_STRICT_FE_KEY")
        seen.add(model)
        original_due = _day(row["planned_date"])
        first_decision = _day(row["first_decision_date"])
        if (row["decision_status"] != "STOP" or first_decision <= original_due
                or (due is not None and due != original_due)):
            raise ValueError(f"FE_STRICT_STATE_MISMATCH: {model}")
        q = row["quantity_at_origin"]
        if q in ("", UNKNOWN):
            quantity = None
        elif q.isascii() and q.isdecimal():
            quantity = int(q)
        else:
            raise ValueError(f"INVALID_FE_QUANTITY: {model}")
        nominal = 0 if quantity == 0 else (
            quantity * rate if quantity is not None and rate is not None else None
        )
        saved = _rate(row["amount_usd"]) if row["amount_usd"] not in ("", UNKNOWN) else None
        if nominal is not None and saved is not None and nominal != saved:
            raise ValueError(f"FE_NOMINAL_REFERENCE_MISMATCH: {model}")
        if quantity == 0:
            state = "ZERO_RECORDED"
        elif nominal is None or due is None:
            state = UNKNOWN
        else:
            state = "OPEN_RECEIVABLE"
        result.append(dict(
            case_id=FE, model=model, prior_shares=quantity, preserved_strict_status=row["decision_status"],
            first_decision_date=row["first_decision_date"], historical_rate_usd=rate,
            record_date=date_of_record, planned_due_date=due, saved_right_usd=saved,
            conditional_state=state, nominal_receivable_usd=nominal,
            cash_delta_from_terms_usd=0, issuer_paid_date=UNKNOWN,
            brokerage_credit=UNKNOWN, actual_spendable=UNKNOWN,
        ))
    if seen != {"H", "B", "M"}:
        raise ValueError("MISSING_STRICT_FE_BOOK")
    return result
