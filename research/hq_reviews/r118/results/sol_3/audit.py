"""Проверка условного состава и границ денежного требования по готовым таблицам"""

import csv
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from fractions import Fraction

from api import UNKNOWN, claim, iso_day, issue_number, nonnegative_int, optional_amount


MODELS = ("H", "B", "M")
YEARS = (2019, 2020, 2021)
R68_END = "2020-12-30"
MICRO = 1_000_000


def _read(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _index(rows, key, label):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError(f"{label}: DUPLICATE_KEY {k}")
        result[k] = row
    return result


def _positions(rows):
    by_close = defaultdict(list)
    for row in rows:
        by_close[nonnegative_int(row["year"]), iso_day(row["date"]).isoformat()].append(row)
    return by_close


def _books(rows):
    by_close = defaultdict(dict)
    for row in rows:
        year = nonnegative_int(row["year"])
        date = iso_day(row["date"]).isoformat()
        model = row["model"]
        if year not in YEARS or model not in MODELS or model in by_close[year, date]:
            raise ValueError(f"INVALID_BOOK_KEY: {year}/{date}/{model}")
        by_close[year, date][model] = row
    return by_close


def validate_register(positions, books):
    """Проверяет численность после торгов и перенос между строками одной книги"""
    by_close = _positions(positions)
    accounts = _books(books)
    if set(by_close) - accounts.keys():
        raise ValueError("POSITION_WITHOUT_BOOK_CLOSE")

    calendars, verified, accepted = {}, {}, {}
    for year in YEARS:
        dates = sorted(date for yr, date in accounts if yr == year)
        if not dates or dates[0] != f"{year - 1}-12-31" or dates[-1] != f"{year}-12-31":
            raise ValueError(f"INCOMPLETE_BOOK_BOUNDARY: {year}")
        calendars[year] = dates
        previous = {model: {} for model in MODELS}
        counts = Counter({"book_closes": 0, "signal_closes": 0})
        for date in dates:
            account = accounts[year, date]
            if set(account) != set(MODELS):
                raise ValueError(f"MISSING_BOOK_ON_CLOSE: {year}/{date}")
            indexed = _index(by_close.get((year, date), []),
                             lambda row: issue_number(row["issue"]), "positions")
            states = {}
            for issue, row in indexed.items():
                states[issue] = {
                    model: (nonnegative_int(row[f"pre_{model}"]),
                            nonnegative_int(row[f"post_{model}"]))
                    for model in MODELS
                }
                if not any(pre or post for pre, post in states[issue].values()):
                    raise ValueError(f"EMPTY_UNION_POSITION_ROW: {year}/{date}/{issue}")
            for model in MODELS:
                pre = {issue: q[model][0] for issue, q in states.items() if q[model][0]}
                post = {issue: q[model][1] for issue, q in states.items() if q[model][1]}
                row = account[model]
                if row["signal"] not in ("0", "1") or row["has_fills"] not in ("0", "1"):
                    raise ValueError(f"INVALID_BOOK_FLAG: {year}/{date}/{model}")
                if pre != previous[model] or len(post) != nonnegative_int(row["position_count"]):
                    raise ValueError(f"REGISTER_RECONCILIATION_FAILED: {year}/{date}/{model}")
                if pre != post and row["has_fills"] == "0":
                    raise ValueError(f"POSITION_CHANGE_WITHOUT_FILL_FLAG: {year}/{date}/{model}")
                previous[model] = post
                counts["book_closes"] += 1
                counts["signal_closes"] += int(row["signal"])
            accepted[year, date] = states
        verified[year] = dict(counts)
    return accounts, calendars, accepted, verified


def _term_key(row):
    return issue_number(row["issue"]), iso_day(row["ex"]).isoformat()


def _mark_key(row):
    return issue_number(row["issue"]), iso_day(row["date"]).isoformat()


def _optional_date(value):
    if value in ("", UNKNOWN, "AFTER_WINDOW"):
        return value or None
    return iso_day(value).isoformat()


def _evidence(terms, marks):
    result = {}
    for (issue, ex), term in terms.items():
        scheduled = iso_day(term["scheduled_pay_date"]).isoformat()
        if scheduled < ex:
            raise ValueError(f"PAYMENT_TERM_BEFORE_EX: {issue}/{ex}")
        mark = marks.get((issue, ex))
        mark_rate = optional_amount(mark["rate"]) if mark is not None else None
        mark_due = _optional_date(mark["due"]) if mark is not None else None
        h_rate = optional_amount(term["gross_per_historical_share"])
        raw = optional_amount(term["provider_raw_usd"])
        basis_flag = mark["first_unknown"] if mark is not None else UNKNOWN
        unit = (
            mark is not None and mark["paths"] in ("1", "2")
            and optional_amount(mark["split"]) == 1 and basis_flag != UNKNOWN
            and (not basis_flag or iso_day(basis_flag) > iso_day(ex))
        )
        result[issue, ex] = {
            "issue": issue, "symbol": term["symbol"], "ex": ex, "scheduled_pay_date": scheduled,
            "historical_rate_usd_per_share": h_rate, "provider_raw_usd": raw,
            "historical_minus_raw_per_share_numeric": (
                h_rate - raw if h_rate is not None and raw is not None else None
            ),
            "raw_basis_relation": UNKNOWN,
            "status": term["status"], "admission": term["admission"], "ex_scope": term["ex_scope"],
            "terms_status": term["terms_status"], "identity_status": term["identity_status"],
            "scheduled_pay_qualifier": term["scheduled_pay_qualifier"],
            "s04_mark_usd": optional_amount(mark["main"]) if mark is not None else None,
            "s04_local_nominal_unit": "CONDITIONAL" if unit else UNKNOWN,
            "s04_rate_usd_per_share": mark_rate, "s04_due": mark_due,
            "s04_terms_check": (
                UNKNOWN if mark_rate is None or mark_due in (None, UNKNOWN, "AFTER_WINDOW")
                or h_rate is None else "MATCH" if (mark_rate, mark_due) == (h_rate, scheduled)
                else "DIFF"
            ),
            "historical_availability": UNKNOWN, "broker_credit": UNKNOWN,
        }
    return result


def _r68(terms, evidence, rows):
    groups = defaultdict(list)
    for row in rows:
        issue, origin = issue_number(row["issue"]), iso_day(row["origin"]).isoformat()
        if (issue, origin) in terms:
            model = row["model"]
            if model not in MODELS:
                raise ValueError(f"INVALID_R68_MODEL: {issue}/{origin}/{model}")
            groups[issue, origin, model].append(row)

    output = []
    for key, term in terms.items():
        issue, ex = key
        for model in MODELS:
            indexed = _index(groups[issue, ex, model], lambda r: r["kind"], "r68_dividends")
            earned, paid = indexed.get("earned"), indexed.get("paid")
            if indexed.keys() - {"earned", "paid"} or (paid is not None and earned is None):
                raise ValueError(f"INVALID_R68_RIGHT_LINK: {issue}/{ex}/{model}")
            if earned is not None and earned["date"] != ex:
                raise ValueError(f"R68_EARNING_DATE_MISMATCH: {issue}/{ex}/{model}")
            if paid is not None and (
                earned["planned"] != paid["planned"] or paid["date"] < ex or paid["date"] > R68_END
            ):
                raise ValueError(f"R68_PAYMENT_KEY_OR_DATE_MISMATCH: {issue}/{ex}/{model}")
            q = nonnegative_int(earned["prior"]) if earned is not None else None
            amounts = claim(q, term) if q is not None else dict(
                historical_usd=None, raw_usd=None, difference_usd=None, status=term["status"],
            )
            observed = Fraction(nonnegative_int(earned["amount_micro"]), MICRO) if earned is not None else None
            historical = amounts["historical_usd"]
            difference = historical - observed if historical is not None and observed is not None else None
            payment = Fraction(nonnegative_int(paid["amount_micro"]), MICRO) if paid is not None else None
            if payment is not None and payment > observed:
                raise ValueError(f"R68_PAYMENT_EXCEEDS_RIGHT: {issue}/{ex}/{model}")
            output.append({
                "issue": issue, "symbol": term["symbol"], "ex": ex, "model": model,
                "quantity_at_ex": q, "recorded_earned_usd": observed,
                **amounts, "historical_minus_r68_earned_usd": difference,
                "s04_terms_check": evidence[key]["s04_terms_check"],
                "candidate_scheduled_pay_date": term["scheduled_pay_date"],
                "recorded_planned_pay_date": earned["planned"] if earned is not None else None,
                "recorded_paid_date": paid["date"] if paid is not None else "",
                "quantity_before_trading_on_paid_date": nonnegative_int(paid["prior"])
                                                        if paid is not None else (
                                                            "" if term["scheduled_pay_date"] > R68_END else None
                                                        ),
                "recorded_paid_usd": payment if paid is not None else "",
                "right_outstanding_at_r68_end_usd": (
                    observed - payment if payment is not None else observed
                ),
                "record_status": (
                    "NO_EARNED_ROW" if earned is None else "PAID_IN_MODEL" if paid is not None
                    else "OPEN_AT_R68_END"
                ),
                "actual_spendable": UNKNOWN,
            })
    return output


def rate_bound(quantity, candidate_rate, balances):
    """Верхняя граница ставки при неотрицательном остатке прочих требований"""
    observed = [(amount, date) for date, amount in balances if amount is not None]
    minimum = min(observed, default=None)
    maximum = max((value for value, _ in observed), default=None)
    complete = bool(balances) and len(observed) == len(balances)
    upper = Fraction(minimum[0], quantity) if minimum is not None and quantity > 0 else None
    candidate_amount = candidate_rate * quantity if candidate_rate is not None else (
        0 if quantity == 0 else None
    )
    slack = minimum[0] - candidate_amount if minimum is not None and candidate_amount is not None else None
    if quantity == 0:
        compatibility = "ZERO_QUANTITY"
    elif slack is not None and slack < 0:
        compatibility = "INCOMPATIBLE"
    elif complete and slack is not None:
        compatibility = "COMPATIBLE"
    else:
        compatibility = UNKNOWN
    return dict(
        observations=len(observed), complete_window=complete,
        min_aggregate_usd=None if minimum is None else minimum[0],
        max_aggregate_usd=maximum,
        first_minimum_day=None if minimum is None else minimum[1],
        min_other_claims_at_candidate_usd=slack,
        lower_rate_usd_per_share=0 if quantity > 0 else "",
        upper_rate_usd_per_share=upper if quantity > 0 else "",
        compatibility=compatibility,
    )


def _r79(terms, evidence, accounts, calendars, states):
    windows, daily = [], []
    for key, term in terms.items():
        issue, ex = key
        year = iso_day(ex).year
        anchor = evidence[key]
        dates = calendars[year]
        due = anchor["scheduled_pay_date"]
        if (year, ex) not in states:
            raise ValueError(f"EX_WITHOUT_BOOK_CLOSE: {year}/{issue}/{ex}")
        start, end = bisect_left(dates, ex), bisect_left(dates, due)
        window = dates[start:end]
        pay_session = dates[end] if end < len(dates) else None
        ex_positions = states[year, ex].get(issue, {})
        pay_positions = states[year, pay_session].get(issue, {}) if pay_session is not None else {}
        for model in MODELS:
            q, post = ex_positions.get(model, (0, 0))
            amounts = claim(q, term)
            balances = [
                (date, optional_amount(accounts[year, date][model]["dividend_receivables_usd"]))
                for date in window
            ]
            nominal_usable = not q or anchor["s04_local_nominal_unit"] != UNKNOWN
            local_rate = anchor["historical_rate_usd_per_share"] if nominal_usable else None
            aggregate_bound = rate_bound(q, local_rate, balances)

            q_pay, post_pay = pay_positions.get(model, (0, 0)) if pay_session is not None else ("", "")
            windows.append({
                "year": year, "issue": issue, "symbol": term["symbol"], "ex": ex, "model": model,
                "quantity_before_ex_trade": q, "quantity_after_ex_trade": post,
                "scheduled_pay_date": due, "first_session_on_or_after_due": pay_session if pay_session is not None else "",
                "quantity_before_trade_on_pay_session": q_pay, "quantity_after_trade_on_pay_session": post_pay,
                "aggregate_on_pay_session_usd_excluded": (
                    optional_amount(accounts[year, pay_session][model]["dividend_receivables_usd"])
                    if pay_session is not None else ""
                ),
                "window_start": window[0] if window else "",
                "window_end_inclusive": window[-1] if window else "",
                "expected_observations": len(window),
                "window_status": "DUE_OUTSIDE_BOOK" if pay_session is None else "BEFORE_DUE",
                "s04_local_nominal_unit": anchor["s04_local_nominal_unit"],
                **amounts, **aggregate_bound,
                "actual_credit": UNKNOWN,
            })
            for date, total in balances:
                historical = amounts["historical_usd"] if nominal_usable else None
                remainder = total - historical if total is not None and historical is not None else None
                daily.append({
                    "year": year, "issue": issue, "ex": ex, "model": model, "date": date,
                    "receivables_usd": total, "candidate_historical_claim_usd": historical,
                    "other_claims_if_candidate_usd": remainder,
                })
    return windows, daily


def audit(root):
    folder = root / "research/hq_reviews/r118/shared"
    scope = json.loads((folder / "scope.json").read_text(encoding="utf-8"))["tables"]
    tables = {name: _read(folder / name)
              for name in ("terms.csv", "marks.csv", "positions.csv", "books.csv")}
    for name, rows in tables.items():
        if len(rows) != scope[name]:
            raise ValueError(f"PROJECTION_COUNT_MISMATCH: {name}")
    terms = _index(tables["terms.csv"], _term_key, "terms")
    marks = _index(tables["marks.csv"], _mark_key, "marks")
    evidence = _evidence(terms, marks)
    r68 = _r68(
        terms, evidence, _read(root / "research/hq_reviews/r117/shared/r68_dividends.csv"),
    )
    books, calendars, states, verified = validate_register(
        tables["positions.csv"], tables["books.csv"],
    )
    windows, daily = _r79(terms, evidence, books, calendars, states)
    return evidence, r68, windows, daily, verified
