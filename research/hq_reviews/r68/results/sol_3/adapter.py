"""Сверка прав на сохраненных счетах и анализ трех условных событий"""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction

MODELS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
INITIAL_DATE = "2019-12-31"
FINAL_DATE = "2020-12-30"
INITIAL_MICRO = 100_000_000_000
U = "UNKNOWN"
MICRO = 1_000_000
CENT = 10_000
EARNED = "earned"
PAID = "paid"


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.row = dict(status=status, key=key, reason=reason)


def need(ok, key, why, status="STOP"):
    if not ok:
        raise Issue(status, key, why)


def iso(value, key):
    need(value not in (None, "", U), key, "MISSING_DATE", U)
    try:
        regular = date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        regular = False
    need(regular, key, "INVALID_DATE")
    return value


def num(raw, key, minimum=None):
    need(raw not in (None, "", U), key, "MISSING_VALUE", U)
    need(type(raw) in (str, int), key, "EXPECTED_INTEGER_MICRO_OR_QUANTITY")
    try:
        got = int(raw)
    except (ValueError, TypeError) as err:
        raise Issue("STOP", key, "EXPECTED_INTEGER_MICRO_OR_QUANTITY") from err
    need(minimum is None or got >= minimum, key, "INVALID_SIGN")
    return got


def indexed(rows, fields, label):
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields.split())
        except KeyError as err:
            raise Issue(U, f"{label}/{err.args[0]}", "MISSING_FIELD") from err
        identifier = "/".join(map(str, key))
        need(all(isinstance(x, str) and x for x in key), f"{label}/{identifier}", "INVALID_KEY")
        need(key not in result, f"{label}/{identifier}", "DUPLICATE_KEY")
        result[key] = row
    return result


def group(items, key):
    result = defaultdict(list)
    for value in items:
        result[key(value)].append(value)
    return result


def calendar(accounts):
    source = indexed(accounts, "model date", "accounts")
    seen = {when for _, when in source}
    dates = sorted(iso(when, "accounts/date") for when in seen)
    need(bool(dates) and dates[0] == INITIAL_DATE, "accounts", "MISSING_INITIAL_CLOSE", U)
    need(len(dates) > 1, "accounts", "NO_COMMON_SESSIONS", U)
    expected = {(m, d) for m in MODELS for d in dates}
    missing, extra = sorted(expected - source.keys()), sorted(source.keys() - expected)
    if missing:
        raise Issue(U, "/".join(missing[0]), "MISSING_BOOK_DATE")
    if extra:
        raise Issue("STOP", "/".join(extra[0]), "UNKNOWN_ACCOUNT")
    states = {}
    for (m, d), row in source.items():
        key = f"{m}/{d}"
        fields = ("cash", "stock", "pending", "rights", "nav", "earned", "paid", "price", "cost")
        state = {}
        for f in fields:
            raw = row.get(f"{f}_micro")
            if d == INITIAL_DATE and f in ("earned", "paid", "price", "cost"):
                need(raw == "", f"{key}/{f}", "EXPECTED_INITIAL_FLOW_NOT_APPLICABLE")
                state[f] = 0
            else:
                state[f] = num(raw, f"{key}/{f}", None if f == "price" else 0)
        need(state["nav"] == sum(state[f] for f in ("cash", "stock", "pending", "rights")), key, "NAV_COMPONENTS_MISMATCH")
        if d == INITIAL_DATE:
            need(state["cash"] == INITIAL_MICRO and not any(state[x] for x in ("stock", "pending", "rights")),
                 key, "WRONG_INITIAL_ACCOUNT")
        states[m, d] = state
    return states, dates[1:]


def lots_panel(lots, states, days):
    rows = indexed(lots, "model date security_id", "lots")
    source = group(rows.items(), lambda item: item[0][:2])
    need(source.keys() <= {(m, d) for m in MODELS for d in days}, "lots", "LOT_OUTSIDE_TRADING_DATES")
    opening, closing = {}, {}
    for model in MODELS:
        previous = {}
        for day in days:
            key = f"{model}/{day}"
            before, after, stock_value = {}, {}, 0
            for (_, _, sid), row in source[model, day]:
                start = num(row.get("prior"), f"{key}/{sid}/prior", 0)
                final = num(row.get("current"), f"{key}/{sid}/current", 0)
                need(start or final, f"{key}/{sid}", "EMPTY_SPARSE_POSITION")
                if start:
                    before[sid] = start
                if final:
                    after[sid] = final
                    stock_value += final * num(row.get("close_cents"), f"{key}/{sid}/close_cents", 1) * CENT
            need(before == previous, key, "INCOMING_POSITIONS_DISAGREE_WITH_PREVIOUS_CLOSE")
            need(states[model, day]["stock"] == stock_value, key, "CLOSING_STOCK_VALUE_MISMATCH")
            opening[model, day], closing[model, day] = before, after
            previous = after
    return opening, closing


def orders_panel(orders, opening, closing):
    source = indexed(orders, "model execution security_id", "orders")
    exits, flow, grouped_day = defaultdict(list), defaultdict(Counter), group(source.items(), lambda item: item[0][:2])
    need(grouped_day.keys() <= opening.keys(), "orders", "ORDER_OUTSIDE_TRADING_DATES")
    for (m, d), prev in opening.items():
        positions = prev.copy()
        for (_, _, sid), row in grouped_day[m, d]:
            key = f"{m}/{d}/{sid}"
            fill, sent, held = (num(row.get(name), f"{key}/{name}") for name in ("filled", "sent", "held"))
            need(sent != 0 and fill * sent >= 0 and abs(fill) <= abs(sent), key, "INVALID_ORDER_OR_FILL")
            need(held == prev.get(sid, 0) and held + fill >= 0, key, "FILL_OR_HELD_QUANTITY_MISMATCH")
            if fill == 0:
                continue
            if held + fill:
                positions[sid] = held + fill
            else:
                positions.pop(sid, None)
                exits[m, sid].append((d, row.get("release") or U))
            nominal = abs(fill) * num(row.get("close_cents"), f"{key}/close_cents", 1) * CENT
            flow[m, d]["buy" if fill > 0 else "sell"] += nominal
        need(positions == closing[m, d], f"{m}/{d}", "FILLS_AND_CLOSING_POSITIONS_MISMATCH")
    return exits, flow


def expected_close(days, planned):
    i = bisect_left(days, planned)
    return days[i] if i < len(days) else None


def claim_ledger(dividends, days, opening, exits, problems):
    table = indexed(dividends, "model origin security_id kind", "dividends")
    earned, paid = {}, {}
    session_index = {d: i for i, d in enumerate(days)}
    for (*atoms, kind), row in table.items():
        model, origin, sid = atoms
        key = f"{model}/{origin}/{sid}/{kind}"
        day = iso(row.get("date"), f"{key}/date")
        condition = (model, day) in opening and origin in session_index and origin <= day
        need(condition and kind in (EARNED, PAID), key, "RIGHT_RECORD_OUTSIDE_CALENDAR_OR_KIND")
        plan = iso(row.get("planned"), f"{key}/planned")
        need(plan >= origin and (kind == PAID or day == origin), key, "INVALID_ORIGIN_OR_PLAN")
        quantity = num(row.get("prior"), f"{key}/prior", 0)
        need(quantity == opening[model, day].get(sid, 0), key, "EVENT_PRIOR_AND_LOTS_MISMATCH")
        value = num(row.get("amount_micro"), f"{key}/amount_micro", 0)
        if kind == EARNED:
            need(quantity > 0 or value == 0, key, "POSITIVE_RIGHT_WITH_ZERO_POSITION")
        (earned if kind == EARNED else paid)[model, origin, sid] = (day, plan, quantity, value)
    extra = sorted(paid.keys() - earned.keys())
    if extra:
        raise Issue(U, "/".join(extra[0]), "PAYMENT_WITHOUT_ORIGIN_RECORD")
    output = []
    for (model, origin, sid), (_, planned, origin_qty, claim) in sorted(earned.items()):
        key = f"{model}/{origin}/{sid}"
        row = paid.get((model, origin, sid))
        due = expected_close(days, planned)
        actual, pay_qty, credited, usable_open, left = U, U, 0, "OUTSIDE_WINDOW", claim
        outcome = "OPEN_AT_HORIZON"
        if row:
            actual, witnessed_plan, pay_qty, credited = row
            need(witnessed_plan == planned and credited == claim and actual == due, key, "PAYOUT_AMOUNT_OR_DATE_CONFLICT")
            later = session_index[actual] + 1
            usable_open = days[later] if later < len(days) else "OUTSIDE_WINDOW"
            outcome, left = "PAID_IN_MODEL", 0
        elif due is not None:
            problems.append(Issue(U, f"{key}/{due}", "DUE_PAYOUT_RECORD_MISSING").row)
            outcome, credited, usable_open, left = "PAYOUT_RECORD_UNKNOWN", U, U, U
        if outcome == "PAYOUT_RECORD_UNKNOWN":
            waiting = U
        else:
            waiting = (session_index[actual] if row else len(days)) - session_index[origin]
        full_sale, release = next(((d, r) for d, r in reversed(exits[model, sid]) if origin <= d <= actual),
                                  ("NONE", "NONE")) if row else ("NONE", "NONE")
        output.append(dict(model=model, security_id=sid, origin=origin, earned_row=True, quantity_at_origin=origin_qty,
                           inferred_rate_micro_per_share=str(Fraction(claim, origin_qty)) if origin_qty else U,
                           claim_micro=claim, planned=planned, paid_close=actual,
                           quantity_before_payment=pay_qty, credited_micro=credited, first_model_open=usable_open,
                           closing_right_at_horizon_micro=left, waiting_closes=waiting,
                           waited_micro_usd_closes=waiting * claim if waiting != U else U,
                           quantity_class="ZERO_POSITION" if not origin_qty else "ZERO_RIGHT" if not claim else "POSITIVE",
                           outcome=outcome, full_sale_before_or_at_payment=full_sale, sale_release_open=release,
                           source_case="BASELINE", actual_payment=U, actual_spendability=U))
    return output


def day_checks(states, days, rights, flow):
    origin = group(rights, lambda row: (row["model"], row["origin"]))
    paid = group((r for r in rights if r["outcome"] == "PAID_IN_MODEL"), lambda r: (r["model"], r["paid_close"]))
    records_by_book = group(rights, lambda r: r["model"])
    uncertain = group((r for r in rights if r["outcome"] == "PAYOUT_RECORD_UNKNOWN"), lambda r: r["model"])
    checks = []
    for m in MODELS:
        prev = states[m, INITIAL_DATE]
        for day in days:
            now = states[m, day]
            key = f"{m}/{day}"
            claim = sum(r["claim_micro"] for r in origin[m, day])
            credit = sum(r["credited_micro"] for r in paid[m, day])
            paid_unknown = any(r["planned"] <= day for r in uncertain[m])
            need(claim == now["earned"], key, "DAILY_EARN_MISMATCH")
            held = U if paid_unknown else sum(r["claim_micro"] for r in records_by_book[m] if r["origin"] <= day and
                                             (r["outcome"] != "PAID_IN_MODEL" or day < r["paid_close"]))
            if not paid_unknown:
                need(credit == now["paid"], key, "DAILY_PAYMENT_MISMATCH")
                need(held == prev["rights"] + claim - credit == now["rights"], key, "RIGHTS_ROLL_FORWARD_MISMATCH")
                movement = flow[m, day]["sell"] - flow[m, day]["buy"] - now["cost"] + credit
                need(now["cash"] + now["pending"] == prev["cash"] + prev["pending"] + movement,
                     key, "CASH_PENDING_DIVIDEND_MISMATCH")
            need(now["nav"] - prev["nav"] == now["price"] + claim - now["cost"], key, "NAV_FLOW_MISMATCH")
            checks.append(dict(model=m, date=day, opening_right_micro=prev["rights"], earned_from_records_micro=claim,
                               paid_from_records_micro=credit if not paid_unknown else U,
                               independent_open_sum_micro=held, saved_earned_micro=now["earned"],
                               saved_paid_micro=now["paid"], saved_close_rights_micro=now["rights"],
                               cash_at_close_micro=now["cash"], check=U if paid_unknown else "OK"))
            prev = now
    return checks


def conditional(boundary, rights, opening):
    rules = indexed(boundary["terms"], "key", "terms")
    uses = indexed(boundary["uses"], "model date security_id", "uses")
    need(len(rules) == 3 and boundary.get("checked") == 9, "boundary", "CONDITIONAL_CASE_COUNT")
    by_claim = {(r["model"], r["origin"], r["security_id"]): r for r in rights}
    recognized, extra_rights, cases = set(), [], []
    for (full,), record in sorted(rules.items()):
        pieces = full.split("/")
        need(len(pieces) == 3, full, "INVALID_CONDITIONAL_KEY")
        signal, origin, sid = pieces
        need(signal < origin and record.get("scenario") == "PLAN_CLOSE_3" and record.get("actual") == U
             and record.get("source_cash") == "STOP" and record.get("source_price") == U,
             full, "CONDITIONAL_SOURCE_STATUS_CONFLICT")
        rates, plans = set(), set()
        start = len(cases)
        for m in MODELS:
            identifier = f"{m}/{origin}/{sid}"
            claim = by_claim.get((m, origin, sid))
            need((m, origin) in opening, identifier, "OUTSIDE_OBSERVED_BOOK_DATE", U)
            qty = opening[m, origin].get(sid, 0)
            use = uses.get((m, origin, sid))
            if qty:
                need(use is not None and claim is not None, identifier, "POSITIVE_DEPENDENCY_NOT_DOCUMENTED", U)
                amount = num(use.get("claim_micro"), f"{identifier}/conditional_claim", 1)
                need(num(use.get("quantity"), f"{identifier}/quantity", 1) == qty == claim["quantity_at_origin"]
                     and amount == claim["claim_micro"] and use.get("scheduled") == claim["planned"],
                     identifier, "CONDITIONAL_USE_AND_LEDGER_MISMATCH")
                recognized.add((m, origin, sid))
                rates.add(Fraction(amount, qty))
                plans.add(claim["planned"])
            else:
                need(use is None and (claim is None or claim["claim_micro"] == 0), identifier, "DEPENDENCY_WITHOUT_POSITION")
            if claim is None:
                claim = dict(model=m, security_id=sid, origin=origin, earned_row=False, quantity_at_origin=0,
                             inferred_rate_micro_per_share=U, claim_micro=0, planned="NO_RIGHT",
                             paid_close="NO_RIGHT", quantity_before_payment=U, credited_micro=0,
                             first_model_open="NO_RIGHT", closing_right_at_horizon_micro=0, waiting_closes=0,
                             waited_micro_usd_closes=0, quantity_class="ZERO_POSITION", outcome="NO_EARN_WITH_ZERO_POSITION",
                             source_case=full, actual_payment=U, actual_spendability=U)
                extra_rights.append(claim)
            else:
                claim["source_case"] = full
            cases.append(dict(signal=signal, origin=origin, security_id=sid, model=m, key=full,
                              depends_on_scenario=bool(qty), quantity_at_origin=qty, recorded_earn=claim["earned_row"],
                              claim_micro=claim["claim_micro"], paid_close=claim["paid_close"],
                              first_model_open=claim["first_model_open"], paid_micro=claim["credited_micro"],
                              open_micro=claim["closing_right_at_horizon_micro"], scenario_hash=record["proposal_sha256"],
                              unconditional_source_cash=record["source_cash"], unconditional_source_price=record["source_price"],
                              actual_payment=U, actual_spendability=U))
        need(len(rates) == len(plans) == 1, full, "SHARED_RATE_OR_PLAN_UNDETERMINED", U if not rates else "STOP")
        for row in cases[start:]:
            row["conditional_rate_micro_per_share"] = str(next(iter(rates)))
            row["conditional_plan"] = next(iter(plans))
    need(recognized == uses.keys(), "boundary/uses", "UNBOUND_CONDITIONAL_USE")
    return cases, extra_rights


def total(values):
    seq = list(values)
    return U if U in seq else sum(seq)


def book_totals(rights, checks, days, measures):
    by_book = group(rights, lambda row: row["model"])
    daily = group(checks, lambda row: row["model"])
    out = []
    for m in MODELS:
        r = by_book[m]
        calendar_rights = sum(row["saved_close_rights_micro"] for row in daily[m])
        closed, waiting = total(row["closing_right_at_horizon_micro"] for row in r), total(row["waited_micro_usd_closes"] for row in r)
        earned = sum(row["claim_micro"] for row in r)
        paid = total(row["credited_micro"] for row in r)
        if closed != U and paid != U:
            need(earned - paid == closed == daily[m][-1]["saved_close_rights_micro"], m, "ANNUAL_RIGHTS_BRIDGE_MISMATCH")
        need(waiting == U or waiting == calendar_rights, m, "DAILY_AVERAGE_AND_RIGHTS_EXPOSURE_MISMATCH")
        anchor = measures["accounts"][m]
        need(earned == anchor["earned_micro"] and days[-1] == anchor["end"]
             and len(days) == anchor["transitions"], m, "MEASURES_BOOK_MISMATCH")
        out.append(dict(model=m, earned_rows=sum(row["earned_row"] for row in r),
                        earned_zero_rows=sum(row["earned_row"] and not row["claim_micro"] for row in r),
                        zero_scenario_no_row=sum(not row["earned_row"] for row in r),
                        positive_rights=sum(row["claim_micro"] > 0 for row in r),
                        paid_rows=sum(row["outcome"] == "PAID_IN_MODEL" for row in r),
                        paid_zero_rows=sum(row["outcome"] == "PAID_IN_MODEL" and not row["credited_micro"] for row in r),
                        usd_wait_micro_closes=waiting, close_balance_sum_micro=calendar_rights, closing_observations=len(days),
                        avg_pending_micro=str(Fraction(calendar_rights, len(days))),
                        accrued_micro=earned, paid_micro=paid, open_micro=closed, actual_spendability=U))
    return out


def sign(a, b):
    if a * b < 0:
        return "FLIP"
    return "ZERO_AT_ONE_RULE" if a != b and (a == 0 or b == 0) else "SAME_SIGN"


def calendar_months(checks, days):
    months = group(days, lambda day: day[:7])
    by_month = group(checks, lambda row: (row["model"], row["date"][:7]))
    results, details = [], []
    for month, dates in months.items():
        values = {}
        for m in MODELS:
            daily = by_month[m, month]
            total_earned = sum(r["saved_earned_micro"] for r in daily)
            total_paid = sum(r["saved_paid_micro"] for r in daily)
            begin, end = daily[0]["opening_right_micro"], daily[-1]["saved_close_rights_micro"]
            need(total_paid - total_earned == begin - end, f"{m}/{month}", "MONTHLY_RIGHTS_BRIDGE_MISMATCH")
            values[m] = row = dict(model=m, month=month, close=dates[-1], start_rights_micro=begin, close_rights_micro=end,
                                  accrued_micro=total_earned, paid_micro=total_paid,
                                  payment_error_micro=total_paid - total_earned,
                                  status="OK" if all(r["check"] == "OK" for r in daily) else U)
            details.append(row)
        for x, y in PAIRS:
            a, b = values[x], values[y]
            earned, paid = (a[k] - b[k] for k in ("accrued_micro", "paid_micro"))
            results.append(dict(pair=f"{x}-{y}", month=month, close=dates[-1], accrued_gap_micro=earned,
                                paid_gap_micro=paid, payment_error_micro=paid - earned,
                                opening_right_gap_micro=a["start_rights_micro"] - b["start_rights_micro"],
                                closing_right_gap_micro=a["close_rights_micro"] - b["close_rights_micro"],
                                sign_change=sign(earned, paid), status="OK" if a["status"] == b["status"] == "OK" else U))
    return details, results


def direction(n):
    return (n > 0) - (n < 0)


def value_at(base, slopes, weights):
    return base + sum(v * w for v, w in zip(slopes, weights, strict=True))


def describe_interval(base, slopes, regime):
    """Точный образ отрезка или куба, с проверяемыми назначениями"""
    slope = sum(slopes)
    one = (Fraction(1),) * len(slopes)
    if regime == "COMMON":
        directions = (direction(slope),) * len(slopes)
        gradient = abs(slope)
        root = str(Fraction(-base, slope)) if slope else "ALL" if base == 0 else "NONE"
    else:
        need(regime == "INDEPENDENT", regime, "UNKNOWN_MULTIPLIER_REGIME")
        directions = tuple(direction(v) for v in slopes)
        gradient = sum(map(abs, slopes))
        root = "HYPERPLANE" if gradient else "ALL" if base == 0 else "NONE"
    xlo = tuple(1 - sign for sign in directions)
    xhi = tuple(1 + sign for sign in directions)
    low, high = value_at(base, slopes, xlo), value_at(base, slopes, xhi)
    nominal = value_at(base, slopes, one)
    radius = Fraction(abs(nominal), gradient) if gradient else Fraction(0) if nominal == 0 else None
    equality = None
    if radius is not None and radius <= 1:
        equality = tuple(1 - direction(nominal) * sign * radius for sign in directions)
        need(value_at(base, slopes, equality) == 0, regime, "ZERO_WITNESS_FAILED")
    status = "CROSS" if low < 0 < high else "TOUCH" if low <= 0 <= high else "NO"
    witness = lambda points: " ".join(map(str, points)) if points is not None else "NONE"
    return dict(lo_micro=low, hi_micro=high, status=status,
                min_multipliers=witness(xlo), max_multipliers=witness(xhi), zero_multipliers=witness(equality),
                zero_location=root, zero_radius_fraction=str(radius) if radius is not None else "NONE",
                zero_in_unit_radius=equality is not None)


def pairs_report(books, cases, months, measures):
    by_book = {r["model"]: r for r in books}
    by_case = {(r["model"], r["key"]): r for r in cases}
    keys = sorted({r["key"] for r in cases})
    pairs, contributions = [], []
    for a, b in PAIRS:
        pair = f"{a}-{b}"
        left, right = by_book[a], by_book[b]
        accrued = left["accrued_micro"] - right["accrued_micro"]
        need(accrued == measures["pairs"][pair]["earned_gap_micro"], pair, "MEASURES_PAIR_MISMATCH")
        accrued_slopes, paid_slopes, open_slopes = [], [], []
        for i, key in enumerate(keys, 1):
            x, y = by_case[a, key], by_case[b, key]
            earned = x["claim_micro"] - y["claim_micro"]
            paid, opened = (x[t] - y[t] if U not in (x[t], y[t]) else U for t in ("paid_micro", "open_micro"))
            accrued_slopes.append(earned)
            paid_slopes.append(paid)
            open_slopes.append(opened)
            contributions.append(dict(pair=pair, event_index=i, key=key, accrued_gap_micro=earned, paid_gap_micro=paid,
                                      open_gap_micro=opened, left_claim_micro=x["claim_micro"], right_claim_micro=y["claim_micro"]))
        slope = sum(accrued_slopes)
        base = accrued - slope
        sensitivities = {}
        for regime in ("COMMON", "INDEPENDENT"):
            sensitivities.update({f"{regime.lower()}_{k}": v for k, v in describe_interval(base, accrued_slopes, regime).items()})
        monthly = [r for r in months if r["pair"] == pair]
        paid = sum(r["paid_gap_micro"] for r in monthly)
        need(sum(r["accrued_gap_micro"] for r in monthly) == accrued, pair, "MONTHLY_GAPS_DO_NOT_ADD")
        max_error = max(monthly, key=lambda row: abs(row["payment_error_micro"]))
        flips = [r["month"] for r in monthly if r["sign_change"] == "FLIP"]
        ties = [r["month"] for r in monthly if r["sign_change"] == "ZERO_AT_ONE_RULE"]
        pairs.append(dict(pair=pair, accrued_gap_micro=accrued, paid_gap_micro=paid, timing_error_micro=paid-accrued,
                          year_sign_change=sign(accrued, paid), scenario_accrued_gap_micro=slope, scenario_paid_gap_micro=total(paid_slopes),
                          scenario_open_gap_micro=total(open_slopes), excluding_scenario_accrued_gap_micro=base,
                          signed_fraction_due_to_scenario=str(Fraction(slope, accrued)) if accrued else U,
                          multiplier_event_order=" ".join(keys), coefficients_micro=" ".join(map(str, accrued_slopes)),
                          max_abs_month_error_micro=abs(max_error["payment_error_micro"]), max_error_signed_micro=max_error["payment_error_micro"],
                          max_error_month=max_error["month"], months_with_strict_flip=" ".join(flips) or "NONE",
                          months_with_zero_under_one_rule=" ".join(ties) or "NONE", **sensitivities))
    return pairs, contributions


def analyze(accounts, lots, orders, dividends, boundary, measures):
    results, problems = {}, []
    try:
        states, days = calendar(accounts)
        opening, closing = lots_panel(lots, states, days)
        exits, flow = orders_panel(orders, opening, closing)
        rights = claim_ledger(dividends, days, opening, exits, problems)
        results["rights"] = rights
        checks = day_checks(states, days, rights, flow)
        results["daily_rights_check"] = checks
        cases, zero_without_row = conditional(boundary, rights, opening)
        results["rights"] = sorted([*rights, *zero_without_row], key=lambda r: (r["model"], r["origin"], r["security_id"]))
        results["open_rights"] = [r for r in results["rights"] if isinstance(r["closing_right_at_horizon_micro"], int)
                                  and r["closing_right_at_horizon_micro"] > 0]
        results["scenario_uses"] = cases
        books = book_totals(results["rights"], checks, days, measures)
        results["books"] = books
        results["book_months"], results["months"] = calendar_months(checks, days)
        results["pairs"], results["event_pair_contributions"] = pairs_report(books, cases, results["months"], measures)
    except Issue as err:
        problems.append(err.row)
    status = "STOP" if any(r["status"] == "STOP" for r in problems) else U if problems else "OK"
    return dict(status=status, issues=problems, tables=results)
