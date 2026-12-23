"""Условная проверка источников цены без допуска пропущенных котировок"""

import csv
import hashlib
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import pyarrow as pa
import pyarrow.parquet as pq


GAPS = "research/hq_reviews/r30/inputs/gaps.csv"
CLOSES = "research/hq_reviews/r25/results/terra_a/closes.csv"
MARKS = "research/hq_reviews/r25/results/sol_1/output/marks.csv"
SESSIONS = "research/hq_reviews/r25/inputs/sessions.csv"
DEPENDENCIES = "research/hq_reviews/r29/inputs/dependencies.csv"
DAILY = "research/data_foundation/s04/development_daily_paths.parquet"
ANCHORS = "research/stage_close/s04_causal/nominal_signal_marks.parquet"
DAILY_METHOD = "research/data_foundation/s04/README.md"
ANCHOR_METHOD = "research/stage_close/s04_causal/README.md"
PINS = {
    GAPS: "e291a1785f2d4f081b278dfbd04473021d5f8d83c5c438dadbf37cf6ec865077",
    CLOSES: "5d125888cf9cb727b0d84f33106d3b5416eae9c406d614465da19479f87c657d",
    MARKS: "5dd1d3919ec2fd43073d17f4f10ed49443ba1f8cd63fbf1e86f893a5569314d0",
    SESSIONS: "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b",
    DEPENDENCIES: "00f0d8463403f25fc3496be1f15ed1e623cab4f48147a65106f00fe704ebb891",
    DAILY: "e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c",
    ANCHORS: "262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e",
    DAILY_METHOD: "37cd6013ca5b6fb9349900ab809f64a1327cfceeedce934c50b98fd84605309f",
    ANCHOR_METHOD: "529fdb944e53270814777910561811c06a18a72987a3d34be4b2d6bf7c18e35c",
}
KEY = ("signal", "date", "security_id")
SPOTLIGHT = {
    ("2020-05-29", "2020-06-12", "CUSIP.58933Y105"): "MRK_JUNE",
    ("2020-09-30", "2020-10-08", "CUSIP.00206R102"): "T_OCTOBER",
    ("2020-11-30", "2020-12-14", "CUSIP.58933Y105"): "MRK_DECEMBER",
    ("2020-11-30", "2020-12-01", "CUSIP.717081103"): "PFE_FIRST_SESSION",
}
FIELDS = (
    "signal", "date", "security_id", "symbol", "case", "group", "execution_day", "active",
    "possible_before", "possible_after", "source_close_usd", "price_status", "admissible_close_usd",
    "event_status", "reason", "authorization", "dividend_candidate_usd", "alternative_event_date", "planned_payment_date",
    "source_rows", "source_quote_status", "cash_failure", "basis_failure", "share_factor_from_anchor",
    "s04_row_check", "unit_check_without_dividend_amount", "basis_check_without_dividend_amount",
    "date_check_without_dividend_amount", "independent_market_quote", "anchor_count", "anchor_accessions",
    "mark_status", "nominal_mark_admitted", "latest_anchor_session", "latest_anchor_published_at_utc", "last_provider_basis_event", "provider_to_nominal_scale",
    "max_relative_anchor_error", "unit_evidence", "basis_evidence", "date_evidence", "needed_for_use",
    "source_path", "source_sha256", "anchor_path", "anchor_sha256", "calendar_path", "calendar_sha256",
    "source_close_path", "source_close_sha256", "gap_path", "gap_sha256", "marks_path", "marks_sha256",
    "dependencies_path", "dependencies_sha256", "daily_method_path", "daily_method_sha256",
    "anchor_method_path", "anchor_method_sha256",
)


class Stop(ValueError):
    """Остановить аудит при подмене или неоднозначности ключа"""

    def __init__(self, reason, key=None):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})


def _require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def _key(row):
    return tuple(row[name] for name in KEY)


def _csv(raw, label):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        fields = reader.fieldnames or []
        _require(fields and len(fields) == len(set(fields)), label + ": invalid header")
        rows = list(reader)
        _require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                 label + ": malformed row")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop(label + ": invalid CSV") from error


def _index(rows, fields, label):
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields)
        except KeyError as error:
            raise Stop(label + ": missing key field") from error
        _require(all(isinstance(value, str) and value and value == value.strip() for value in key),
                 label + ": invalid key")
        _require(key not in result, label + ": duplicate key", dict(zip(fields, key)))
        result[key] = row
    return result


def _number(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise Stop("invalid numeric value") from error
    _require(number.is_finite(), "non-finite numeric value")
    return number


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        _require(parsed.isoformat() == value, "noncanonical date")
        return parsed
    except (ValueError, TypeError) as error:
        raise Stop("invalid date") from error


def _same_number(left, right):
    return _number(left) == _number(right)


def _arrow_day(value):
    _require(isinstance(value, datetime) and value.time() == datetime.min.time(), "invalid source date")
    return value.date().isoformat()


def _optional_date(value):
    return "" if value is None else _arrow_day(value)


def _read_pinned(read):
    raw = {}
    for path, digest in PINS.items():
        data = read(path)
        _require(isinstance(data, bytes), "source reader must return bytes", {"path": path})
        _require(hashlib.sha256(data).hexdigest() == digest, "source SHA mismatch", {"path": path})
        raw[path] = data
    return raw


def _load(read):
    """Прочитать только ключи 43 пропусков из закрепленных parquet"""
    raw = _read_pinned(read)
    gaps = _csv(raw[GAPS], "gaps")
    indexed = _index(gaps, KEY, "gaps")
    _require(len(indexed) == 43, "expected 43 distinct gaps")
    for row in gaps:
        signal, day = _date(row["signal"]), _date(row["date"])
        _require(date(2019, 12, 31) <= signal < day <= date(2020, 12, 30),
                 "gap outside development interval", dict(zip(KEY, _key(row))))
    dates_filter = [[("signal_date", "=", datetime.fromisoformat(row["signal"])),
                     ("date", "=", datetime.fromisoformat(row["date"])),
                     ("security_id", "=", row["security_id"])] for row in gaps]
    anchors_filter = [[("signal_date", "=", datetime.fromisoformat(signal)),
                       ("security_id", "=", security)] for signal, security in
                      sorted({(row["signal"], row["security_id"]) for row in gaps})]
    try:
        daily = pq.read_table(pa.BufferReader(raw[DAILY]), filters=dates_filter,
                              columns=["signal_date", "date", "security_id", "nominal_close_candidate_usd",
                                       "quote_status", "share_factor_from_anchor", "cash_failure", "basis_failure"]).to_pylist()
        anchors = pq.read_table(pa.BufferReader(raw[ANCHORS]), filters=anchors_filter,
                                columns=["signal_date", "signal_at_utc", "security_id", "source_symbol",
                                         "nominal_mark_admitted", "anchor_count", "anchor_accessions",
                                         "latest_anchor_session", "latest_anchor_published_at_utc",
                                         "last_provider_basis_event", "provider_to_nominal_scale",
                                         "max_relative_anchor_error"]).to_pylist()
    except (pa.ArrowException, ValueError, TypeError) as error:
        raise Stop("cannot read pinned source parquet") from error
    for item in daily:
        item["signal"] = _arrow_day(item.pop("signal_date"))
        item["date"] = _arrow_day(item["date"])
    for item in anchors:
        item["signal"] = _arrow_day(item.pop("signal_date"))
    return {
        "gaps": gaps,
        "closes": _csv(raw[CLOSES], "closes"),
        "marks": _csv(raw[MARKS], "marks"),
        "sessions": _csv(raw[SESSIONS], "sessions"),
        "dependencies": _csv(raw[DEPENDENCIES], "dependencies"),
        "daily": daily,
        "anchors": anchors,
    }


def _anchor(mark, source, key):
    """Проверить поля якоря, не подтверждая факт исполнения"""
    _require(mark["source_symbol"] == source["source_symbol"], "anchor symbol mismatch", key)
    _require(mark["signal_at_utc"] == source["signal_at_utc"].isoformat(), "anchor signal time mismatch", key)
    _require(mark["nominal_mark_admitted"] in ("0", "1") and
             (mark["nominal_mark_admitted"] == "1") == source["nominal_mark_admitted"],
             "anchor admission mismatch", key)
    for name in ("anchor_count", "provider_to_nominal_scale", "max_relative_anchor_error"):
        value = source[name]
        _require((not mark[name] and value is None) or
                 (bool(mark[name]) and value is not None and _same_number(mark[name], value)),
                 "anchor numeric mismatch: " + name, key)
    for name in ("latest_anchor_session", "last_provider_basis_event"):
        _require(mark[name] == _optional_date(source[name]), "anchor date mismatch: " + name, key)
    published = source["latest_anchor_published_at_utc"]
    _require(mark["latest_anchor_published_at_utc"] == ("" if published is None else published.isoformat()),
             "anchor publication mismatch", key)
    _require(mark["anchor_accessions"] == source["anchor_accessions"], "anchor accessions mismatch", key)


def _audit(tables):
    gaps = _index(tables["gaps"], KEY, "gaps")
    closes = _index(tables["closes"], KEY, "closes")
    marks = _index(tables["marks"], ("signal", "security_id"), "marks")
    sessions = _index(tables["sessions"], ("signal", "date"), "sessions")
    dependencies = _index(tables["dependencies"], KEY, "dependencies")
    daily = _index(tables["daily"], KEY, "source daily")
    anchors = _index(tables["anchors"], ("signal", "security_id"), "source anchors")
    _require(len(gaps) == 43 and len(dependencies) == 43 and set(gaps) == set(dependencies),
             "gap and dependency keys differ")
    _require(len(closes) == 10319 and len(marks) == 490 and len(sessions) == 252,
             "pinned source coverage differs")
    _require({key for key, row in closes.items() if row["admissible"] == "UNKNOWN"} == set(gaps),
             "gap keys do not equal all UNKNOWN close keys")
    _require({key for key, row in gaps.items() if row["possible_after"] == "1"} ==
             {key for key, value in SPOTLIGHT.items() if value != "PFE_FIRST_SESSION"},
             "possible-position cases differ")
    _require(set(daily).issubset(gaps), "unexpected source daily key")
    _require(set(anchors) == {(signal, security) for signal, _, security in gaps},
             "source anchor key set differs")
    output = []
    for item in sorted(gaps):
        gap, row, dep = gaps[item], closes.get(item), dependencies[item]
        context = dict(zip(KEY, item))
        _require(row is not None, "missing R25 close key", context)
        _require((item[0], item[1]) in sessions, "date absent from pinned calendar", context)
        _require(date(2019, 12, 31) <= _date(item[0]) < _date(item[1]) <= date(2020, 12, 30),
                 "invalid development date", context)
        _require(gap["price"] == "UNKNOWN" and gap["authorization"] == "NONE" and
                 dep["price"] == "UNKNOWN" and dep["authorization"] == "NONE" and
                 row["admissible"] == "UNKNOWN" and row["admissible_close_usd"] == "",
                 "source UNKNOWN or authorization changed", context)
        _require(row["reason"] == gap["reason"] and row["source_close_usd"] == gap["source_close_usd"] and
                 dep["event"] == gap["event"] and dep["symbol"] == gap["symbol"],
                 "gap metadata disagrees with source", context)
        _require(gap["execution_day"] in ("0", "1") and gap["active"] in ("0", "1") and
                 gap["possible_before"] in ("0", "1") and gap["possible_after"] in ("0", "1"),
                 "invalid schedule flag", context)
        mark = marks.get((item[0], item[2]))
        anchor = anchors[(item[0], item[2])]
        _require(mark is not None and mark["active"] == gap["active"], "missing or changed signal mark", context)
        _anchor(mark, anchor, context)
        source = daily.get(item)
        if source is None:
            _require(row["source_rows"] == "0" and gap["reason"] == "SOURCE_MISSING" and
                     not row["source_close_usd"] and gap["symbol"] == "PFE", "unexpected missing source", context)
            source_check = "SOURCE_ROW_ABSENT"
        else:
            _require(row["source_rows"] == "1" and row["source_status"] == source["quote_status"],
                     "source quote status mismatch", context)
            _require(row["cash_failure"] == str(source["cash_failure"]).lower() and
                     row["basis_failure"] == str(source["basis_failure"]).lower() and
                     _same_number(row["share_factor_from_anchor"], source["share_factor_from_anchor"]),
                     "source factor or flags mismatch", context)
            price = source["nominal_close_candidate_usd"]
            _require((price is None and not row["source_close_usd"]) or
                     (price is not None and bool(row["source_close_usd"]) and
                      _same_number(price, row["source_close_usd"])), "source price mismatch", context)
            source_check = "S04_ROW_MATCH"
        if gap["reason"] == "CASH_FAILURE":
            _require(source is not None and source["cash_failure"] is True and source["basis_failure"] is False and
                     source["quote_status"] == "conditional_nominal_vendor_close" and
                     _number(source["share_factor_from_anchor"]) == 1 and
                     _number(source["nominal_close_candidate_usd"]) > 0 and gap["event"] == "STOP",
                     "invalid cash-flagged candidate", context)
            _require(row["unit"] == "USD" and row["unit_evidence"] == "nominal_close_candidate_usd",
                     "unit source field changed", context)
            _require(mark["nominal_mark_admitted"] == "1" and _number(mark["anchor_count"]) >= 2 and
                     _number(mark["provider_to_nominal_scale"]) > 0 and
                     0 <= _number(mark["max_relative_anchor_error"]) <= Decimal("0.0005"),
                     "insufficient conditional anchors", context)
            accessions = mark["anchor_accessions"].split("|")
            _require(len(accessions) == int(_number(mark["anchor_count"])) and len(set(accessions)) == len(accessions)
                     and all(accessions), "anchor accessions incomplete", context)
            published = datetime.fromisoformat(mark["latest_anchor_published_at_utc"])
            signal_at = datetime.fromisoformat(mark["signal_at_utc"])
            _require(published.tzinfo is not None and signal_at.tzinfo is not None and
                     published <= signal_at and _date(mark["latest_anchor_session"]) <= _date(item[0]),
                     "anchor not known at signal", context)
            if mark["last_provider_basis_event"]:
                _require(_date(mark["last_provider_basis_event"]) <= _date(item[0]), "future anchor event", context)
            group = "CASH_CANDIDATE"
            unit_check = "CONDITIONAL_PRIOR_HOLDINGS_ANCHOR"
            basis_check = "PARTIAL_MODEL_FACTOR_AND_FLAG"
            date_check = "SOURCE_ROW_AND_SESSION_MATCH"
            unit_evidence = "S04 causal SPY holdings anchor pre-signal; USD is source field convention, not a currency field"
            basis_evidence = "S04 cumulative factor 1 and basis_failure false; same provider and model, no independent date-specific basis proof"
            date_evidence = "S04 row date matches R25 session key; no independent confirmation of market close time or trade"
            needed = "Verify date-specific nominal USD quote and corporate-action basis independently; separately resolve rights or approved nondependence"
        else:
            expected_event = "STOP" if item == ("2020-10-30", "2020-11-17", "CUSIP.717081103") else "NO_SOURCE_ROW"
            _require(gap["symbol"] == "PFE" and not row["source_close_usd"] and gap["event"] == expected_event,
                     "unexpected non-cash missing key", context)
            group = "PFE_MISSING_OR_BASIS"
            unit_check = basis_check = date_check = "UNKNOWN"
            unit_evidence = "No admissible same-day nominal quote"
            basis_evidence = "Unresolved PFE basis or source row absent; no carrying prior price"
            date_evidence = "Calendar session key exists, but no admissible price observation on this key"
            needed = "Obtain same-date price and post-action share-basis evidence; resolve outstanding PFE rights independently"
        candidate = dep["candidate_close_not_admitted"]
        if candidate:
            _require(row["source_close_usd"] and _same_number(candidate, row["source_close_usd"]),
                     "candidate close mismatch", context)
        dividend = dep["candidate_per_share_not_admitted"]
        if dividend:
            _require(_number(dividend) > 0, "invalid dividend candidate", context)
        output.append(dict(
            signal=item[0], date=item[1], security_id=item[2], symbol=gap["symbol"], case=SPOTLIGHT.get(item, ""),
            group=group, execution_day=gap["execution_day"], active=gap["active"],
            possible_before=gap["possible_before"], possible_after=gap["possible_after"],
            source_close_usd=row["source_close_usd"], price_status="UNKNOWN", admissible_close_usd="",
            event_status=gap["event"], reason=gap["reason"], authorization="NONE",
            dividend_candidate_usd=dividend, alternative_event_date=dep["alternative"], planned_payment_date=dep["plan"], source_rows=row["source_rows"],
            source_quote_status=row["source_status"], cash_failure=row["cash_failure"], basis_failure=row["basis_failure"],
            share_factor_from_anchor=row["share_factor_from_anchor"], s04_row_check=source_check,
            unit_check_without_dividend_amount=unit_check, basis_check_without_dividend_amount=basis_check,
            date_check_without_dividend_amount=date_check, independent_market_quote="NOT_ESTABLISHED",
            anchor_count=mark["anchor_count"], anchor_accessions=mark["anchor_accessions"],
            mark_status=mark["mark_status"], nominal_mark_admitted=mark["nominal_mark_admitted"],
            latest_anchor_session=mark["latest_anchor_session"],
            latest_anchor_published_at_utc=mark["latest_anchor_published_at_utc"],
            last_provider_basis_event=mark["last_provider_basis_event"],
            provider_to_nominal_scale=mark["provider_to_nominal_scale"], max_relative_anchor_error=mark["max_relative_anchor_error"],
            unit_evidence=unit_evidence, basis_evidence=basis_evidence, date_evidence=date_evidence, needed_for_use=needed,
            source_path=DAILY, source_sha256=PINS[DAILY], anchor_path=ANCHORS, anchor_sha256=PINS[ANCHORS],
            calendar_path=SESSIONS, calendar_sha256=PINS[SESSIONS], source_close_path=CLOSES, source_close_sha256=PINS[CLOSES],
            gap_path=GAPS, gap_sha256=PINS[GAPS], marks_path=MARKS, marks_sha256=PINS[MARKS],
            dependencies_path=DEPENDENCIES, dependencies_sha256=PINS[DEPENDENCIES],
            daily_method_path=DAILY_METHOD, daily_method_sha256=PINS[DAILY_METHOD],
            anchor_method_path=ANCHOR_METHOD, anchor_method_sha256=PINS[ANCHOR_METHOD]))
    _require(sum(row["group"] == "CASH_CANDIDATE" for row in output) == 13 and
             sum(row["group"] == "PFE_MISSING_OR_BASIS" for row in output) == 30,
             "cash or PFE gap count differs")
    _require({row["case"] for row in output if row["case"]} == set(SPOTLIGHT.values()), "spotlight cases missing")
    first = next(row for row in output if row["case"] == "PFE_FIRST_SESSION")
    _require(first["execution_day"] == "1" and first["active"] == "0" and first["s04_row_check"] == "SOURCE_ROW_ABSENT",
             "PFE first session changed")
    return output


def build(read):
    """Построить 43 строки из независимо закрепленных источников"""
    return _audit(_load(read))
