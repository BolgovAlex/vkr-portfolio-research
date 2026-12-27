"""Дивидендные права, условные исходы и точные границы разности потерь"""

import csv
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
HQ = "research/hq_reviews"
U = "UNKNOWN"
H, B = "history", "boosted_market"
LEVELS = (Fraction(1, 20), Fraction(1, 2), Fraction(19, 20))
QUANTILES = ("q05", "q50", "q95")
PAIR_KEY = ("signal", "security_id")
PAIR_COUNT = 176
DEC_SIGNAL = "2020-11-30"


class Issue(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.row = dict(key=key, reason=reason)


def need(test, key, reason):
    if not test:
        raise Issue(key, reason)


def iso(value, key):
    try:
        regular = date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        regular = False
    need(regular, key, "INVALID_DATE")
    return value


def exact(value, key, optional=False):
    if optional and value == U:
        return None
    try:
        return Fraction(Decimal(value))
    except (InvalidOperation, ValueError, OverflowError, TypeError) as err:
        raise Issue(key, "INVALID_DECIMAL") from err


def money(value):
    if value is None:
        return U
    with localcontext() as ctx:
        ctx.prec = max(40, len(str(abs(value.numerator))) + len(str(value.denominator)) + 4)
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


def copy_rows(path, fields):
    need(path.is_file(), path.name, "MISSING_INPUT")
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        names = reader.fieldnames or []
        need(set(fields.split()) <= set(names) and len(names) == len(set(names)), path.name, "SCHEMA_MISMATCH")
        records = list(reader)
        need(all(None not in row and None not in row.values() for row in records), path.name, "ROW_WIDTH")
        return records


def keyed(data, fields, context):
    table = {}
    for row in data:
        key = tuple(row[name] for name in fields)
        need(all(key) and key not in table, f"{context}/{'/'.join(key)}", "EMPTY_OR_DUPLICATE_KEY")
        table[key] = row
    return table


def grouped(data, key):
    result = defaultdict(list)
    for row in data:
        result[key(row)].append(row)
    return result


def group_by_pair(rows):
    return grouped(rows, lambda r: (r["signal"], r["security_id"]))


def panel_grid(folder):
    panel = keyed(copy_rows(folder / "panel.csv",
                           "signal security_id ordinal entry exit end entry_usd exit_usd known_rights_usd missing status"),
                  PAIR_KEY, "panel")
    by_signal = grouped(panel.values(), lambda r: r["signal"])
    signals = sorted(by_signal)
    need(len(signals) == 12 and signals[0] == "2019-12-31" and signals[-1] == DEC_SIGNAL, "panel", "SIGNAL_GRID_MISMATCH")
    details = {}
    for signal in signals:
        rows = by_signal[signal]
        need(len(rows) == 16 and {r["ordinal"] for r in rows} == {str(i) for i in range(1, 17)},
             signal, "ORDINAL_COVERAGE")
        dates = {(r["entry"], r["exit"], r["end"]) for r in rows}
        need(len(dates) == 1, signal, "INCONSISTENT_HORIZON")
        entry, exit_, end = next(iter(dates))
        need(iso(signal, signal) < iso(entry, signal) <= iso(end, signal)
             and (exit_ == U if signal == DEC_SIGNAL else end < iso(exit_, signal)), signal, "INVALID_HORIZON")
        for r in rows:
            status = r["status"]
            need(status == "INCOMPLETE" if signal == DEC_SIGNAL else status in ("CONDITIONAL", U),
                 f"{signal}/{r['security_id']}", "INVALID_PANEL_STATUS")
        details[signal] = (entry, exit_, end)
    for signal, next_signal in zip(signals, signals[1:]):
        need(details[signal][1] == details[next_signal][0] and details[signal][2] == next_signal,
             signal, "EXIT_DOES_NOT_MEET_NEXT_ENTRY")
    return panel


def source_forecasts(path, panel):
    rows = keyed(copy_rows(path, "signal security_id method ordinal q05 q50 q95 last_train_exit status release_at_utc"),
                 (*PAIR_KEY, "method"), "forecasts")
    expected = {(s, sid, m) for s, sid in panel for m in (H, B)}
    if expected != rows.keys():
        key = sorted((expected - rows.keys()) or (rows.keys() - expected))[0]
        raise Issue(f"forecasts/{'/'.join(key)}", "FORECAST_KEY_COVERAGE")
    table = {}
    for key, row in rows.items():
        name = "/".join(key)
        need(iso(row["last_train_exit"], name) < row["signal"] and row["status"] == "PASS"
             and row["ordinal"] == panel[key[:2]]["ordinal"], name, "FORECAST_PROVENANCE_OR_ORDINAL")
        quantiles = tuple(exact(row[q], f"{name}/{q}") for q in QUANTILES)
        need(quantiles == tuple(sorted(quantiles)), name, "CROSSED_QUANTILES")
        table[key] = quantiles
    return table


def metadata(folder, panel):
    e = keyed(copy_rows(folder / "events.csv", "signal security_id date boundary event_type usability rate_usd scheduled"),
              (*PAIR_KEY, "date"), "events")
    g = keyed(copy_rows(folder / "gaps.csv", "signal security_id date kind reason"),
              (*PAIR_KEY, "date", "kind"), "gaps")
    for section, table in (("events", e), ("gaps", g)):
        for (signal, sid, day, *other), row in table.items():
            prior = panel.get((signal, sid))
            key = f"{section}/{signal}/{sid}/{day}"
            need(prior is not None, key, "ROW_OUTSIDE_PANEL")
            upper = prior["end"] if prior["exit"] == U else prior["exit"]
            need(prior["entry"] <= iso(day, key) <= upper, key, "ROW_OUTSIDE_INTERVAL")
            if section == "events":
                boundary = "ENTRY" if day == prior["entry"] else "EXIT" if day == prior["exit"] else "INSIDE"
                need(row["boundary"] == boundary, key, "EVENT_BOUNDARY_MISMATCH")
            else:
                need(row["kind"] in ("CASH", "PRICE", "BASIS") and row["reason"] != "", key, "INVALID_GAP")
    for physical_key, same in grouped(e.values(), lambda r: (r["date"], r["security_id"])).items():
        if len(same) > 1:
            versions = {(r["event_type"], r["usability"], exact(r["rate_usd"], "/".join(physical_key), optional=True),
                         r["scheduled"]) for r in same}
            need(len(versions) == 1 and sorted(r["boundary"] for r in same) == ["ENTRY", "EXIT"],
                 "/".join(physical_key), "EVENT_STITCH_CONFLICT")
    event_pairs, gap_pairs = group_by_pair(e.values()), group_by_pair(g.values())
    for key, r in panel.items():
        expected = set(r["missing"].split("|")) if r["missing"] != "NONE" else set()
        actual = {g["kind"] for g in gap_pairs[key]}
        need(expected == actual, "/".join(key), "GAPS_AND_PANEL_FLAGS_CONFLICT")
        if r["status"] != "INCOMPLETE":
            need((not actual) == (r["status"] == "CONDITIONAL"), "/".join(key), "GAPS_AND_PANEL_STATUS_CONFLICT")
    return event_pairs, gap_pairs


def stitches(panel):
    references = defaultdict(dict)
    for key, row in panel.items():
        for phase in ("entry", "exit"):
            when = row[phase]
            if when != U:
                references[when, key[1]][phase] = (key[0], exact(row[f"{phase}_usd"], "/".join(key), optional=True))
    evidence, conflicts = [], set()
    for (day, sid), phases in sorted(references.items()):
        if phases.keys() != {"entry", "exit"}:
            continue
        next_signal, entry = phases["entry"]
        past_signal, exit_ = phases["exit"]
        status = "MATCH" if entry is not None and entry == exit_ else U
        if status == U:
            conflicts.update(((past_signal, sid, "exit"), (next_signal, sid, "entry")))
        evidence.append(dict(date=day, security_id=sid, outgoing_signal=past_signal, incoming_signal=next_signal,
                             outgoing_exit_usd=money(exit_), incoming_entry_usd=money(entry), status=status))
    return evidence, conflicts


def rights_for_pair(pair, events):
    active, diagnostics = [], []
    for row in events:
        key = f"{pair['signal']}/{pair['security_id']}/{row['date']}"
        rate = exact(row["rate_usd"], key, optional=True)
        allowed = row["event_type"] == "dividends" and row["usability"] == "CONDITIONAL"
        need(rate is None or (allowed and rate >= 0), key, "INCONSISTENT_EVENT_AMOUNT")
        raw_plan = row["scheduled"]
        plan = iso(raw_plan, key) if raw_plan != U else None
        need(plan is None or plan >= row["date"], key, "PAYMENT_PLAN_BEFORE_EX")
        include = row["boundary"] != "ENTRY"
        timed = ("ENTRY_EXCLUDED" if not include else U if plan is None else
                 "AFTER_EXIT" if plan > pair["exit"] else "ON_OR_BEFORE_EXIT")
        if include:
            active.append((row, rate, timed))
        diagnostics.append(dict(**row, entitlement="INCLUDED" if include else "EXCLUDED", payment_timing=timed,
                                known_included_usd=money(rate) if include else "0",
                                plan_variant_usd=("0" if not include or timed == "AFTER_EXIT" else money(rate)
                                                  if timed != U or rate == 0 else U)))
    known = sum((rate for _, rate, _ in active if rate is not None), Fraction(0))
    need(known == exact(pair["known_rights_usd"], f"{pair['signal']}/{pair['security_id']}/known_rights_usd"),
         f"{pair['signal']}/{pair['security_id']}", "RIGHTS_AND_PANEL_AMOUNT_CONFLICT")
    scheduled = sum((rate for _, rate, timed in active if rate is not None and timed == "ON_OR_BEFORE_EXIT"), Fraction(0))
    if any(rate is None or (rate != 0 and timed == U) for _, rate, timed in active):
        scheduled = None
    return known, scheduled, active, diagnostics


def score(y, h, b):
    """Три парные pinball-потери на одной доходности и их среднее в б.п."""
    def loss(q):
        return [(t - (y < x)) * (y - x) * 10_000 for t, x in zip(LEVELS, q, strict=True)]

    lh, lb = loss(h), loss(b)
    deltas = tuple(x - z for x, z in zip(lb, lh, strict=True))
    return sum(lh) / 3, sum(lb) / 3, sum(deltas) / 3, deltas


def extrema(h, b, low):
    knots = sorted({low, *(q for q in (*h, *b) if q >= low)})
    values = [(y, score(y, h, b)[2]) for y in knots]
    lower = min(values, key=lambda a: (a[1], a[0]))
    upper = min(values, key=lambda a: (-a[1], a[0]))
    return lower, upper, values


def allowed_lower(pe, pu, known, active, gaps):
    """Уточнение только при неизвестной неотрицательной выплате и общей базе"""
    if pe is None or pu is None or not gaps or any(r["event_type"] != "dividends" for r, _, _ in active):
        return None
    uncertain_rights = {event["date"] for event, rate, _ in active if rate is None}
    cash_days = {r["date"] for r in gaps if r["kind"] == "CASH" and r["reason"] == "unresolved_cash_amount_or_payment"}
    explained = all((r["kind"] == "CASH" and r["date"] in cash_days) or
                    (r["kind"] == "PRICE" and r["reason"] == "CASH_FAILURE" and r["date"] in cash_days) for r in gaps)
    if not cash_days or cash_days != uncertain_rights or not explained:
        return None
    return (pu + known) / pe - 1


def sign_change(before, after):
    if before is None or after is None:
        return U
    if before * after < 0:
        return "FLIP"
    return "TOUCH" if before != after and (before == 0 or after == 0) else "SAME_SIGN"


def evaluation(prefix, y, h, b):
    metric = score(y, h, b) if y is not None else (None, None, None, (None, None, None))
    h_bp, b_bp, delta, levels = metric
    return {f"{prefix}_y": y, f"{prefix}_h_bp": h_bp, f"{prefix}_b_bp": b_bp, f"{prefix}_delta_bp": delta,
            **dict(zip((f"{prefix}_d{t}_bp" for t in ("05", "50", "95")), levels, strict=True))}


def pair_bounds(pair, pe, pu, known, active, gaps, conflict, h, b, observed_gap):
    status = U if conflict else pair["status"]
    data = dict(signal=pair["signal"], security_id=pair["security_id"], status=status,
                known_usd=money(pu + known) if pu is not None else U)
    evidence = []
    m = None if conflict else allowed_lower(pe, pu, known, active, gaps)
    if status == "CONDITIONAL":
        lo = hi = tight_lo = tight_hi = observed_gap
    else:
        results = {}
        for regime, start in (("UNIVERSAL", Fraction(-1)), ("TIGHT", m if m is not None else Fraction(-1))):
            a, z, values = extrema(h, b, start)
            for y, delta in values:
                extra = (1 + y) * pe - pu - known if m is not None and y >= m else None
                evidence.append(dict(signal=pair["signal"], security_id=pair["security_id"], regime=regime, lower_y=start,
                                     candidate_y=y, delta_bp=delta, min_witness=(y, delta) == a, max_witness=(y, delta) == z,
                                     implied_extra_right_usd=extra))
            results[regime] = a[1], z[1]
        lo, hi = results["UNIVERSAL"]
        tight_lo, tight_hi = results["TIGHT"]
    kinds = {r["kind"] for r in gaps}
    if conflict:
        kinds.add("PRICE_VERSION_CONFLICT")
    data.update(lo_bp=lo, hi_bp=hi, tight_lo_bp=tight_lo, tight_hi_bp=tight_hi,
                sharp_lower_y=m if m is not None else (None if status == "CONDITIONAL" else Fraction(-1)),
                refinement="KNOWN_ENDS_POSITIVE_DIVIDEND" if m is not None else
                "OBSERVED" if status == "CONDITIONAL" else "UNIVERSAL_ONLY",
                missing="|".join(sorted(kinds)) or "NONE", known_rights_usd=money(known))
    return data, evidence


def observe(pair, source, book, gaps, conflicts):
    signal, sid = (pair[name] for name in PAIR_KEY)
    name = f"{signal}/{sid}"
    blocked = {phase for phase in ("entry", "exit") if (signal, sid, phase) in conflicts}
    left = exact(pair["entry_usd"], f"{name}/entry", optional=True)
    right = exact(pair["exit_usd"], f"{name}/exit", optional=True)
    need((left is None or left > 0) and (right is None or right >= 0), name, "INVALID_ENDPOINT_PRICE")
    pe = None if "entry" in blocked else left
    pu = None if "exit" in blocked else right
    known, scheduled, active, events = rights_for_pair(pair, source)
    unknown_rights = {event["date"] for event, rate, _ in active if rate is None and event["event_type"] == "dividends"}
    declared_cash_gaps = {row["date"] for row in gaps if row["kind"] == "CASH"}
    need(unknown_rights == declared_cash_gaps, name, "UNKNOWN_RIGHT_AND_CASH_GAP_CONFLICT")
    known_endpoints = pe is not None and pu is not None
    status = U if blocked else pair["status"]
    if status == "CONDITIONAL":
        need(known_endpoints and not unknown_rights, name, "CONDITIONAL_WITHOUT_PRICE_OR_RIGHT")
    price_y = pu / pe - 1 if known_endpoints else None
    gross_y = (pu + known) / pe - 1 if status == "CONDITIONAL" else None
    plan_y = (pu + scheduled) / pe - 1 if gross_y is not None and scheduled is not None else None
    h, b = book[signal, sid, H], book[signal, sid, B]
    data = dict(signal=signal, security_id=sid, entry=pair["entry"], exit=pair["exit"], status=status,
                entry_usd=money(pe), exit_usd=money(pu), rights_usd=money(known) if gross_y is not None else U,
                known_rights_usd=money(known), plan_usd=money(scheduled) if plan_y is not None else U,
                rights_uplift_bp=known / pe * 10_000 if gross_y is not None else None,
                scope_price="ENDPOINT_DIAGNOSTIC" if price_y is not None else U)
    for variant, y in (("gross", gross_y), ("price", price_y), ("plan", plan_y)):
        data.update(evaluation(variant, y, h, b))
    data["price_to_gross"] = sign_change(data["price_delta_bp"], data["gross_delta_bp"])
    data["gross_to_plan"] = sign_change(data["gross_delta_bp"], data["plan_delta_bp"])
    for row in events:
        rate = exact(row["rate_usd"], name, optional=True)
        row["entry_usd"] = money(pe)
        row["included_right_bp"] = Fraction(0) if row["entitlement"] == "EXCLUDED" else rate * 10_000 / pe if rate is not None and pe else None
    bound, evidence = pair_bounds(pair, pe, pu, known, active, gaps, bool(blocked), h, b, data["gross_delta_bp"])
    data["diagnostic_note"] = bound["missing"]
    return bound, data, evidence, events


def mean(values):
    return sum(values) / len(values) if values else None


def by_signal(outcomes):
    answer = []
    for signal, rows in sorted(grouped(outcomes, lambda r: r["signal"]).items()):
        sample = [r for r in rows if r["gross_delta_bp"] is not None]
        pay_sample = [r for r in sample if r["plan_delta_bp"] is not None]
        gross = mean([r["gross_delta_bp"] for r in sample])
        price = mean([r["price_delta_bp"] for r in sample])
        plan = mean([r["plan_delta_bp"] for r in pay_sample])
        pay_mean_gross = mean([r["gross_delta_bp"] for r in pay_sample])
        levels = {f"gross_d{t}_bp": mean([r[f"gross_d{t}_bp"] for r in sample]) for t in ("05", "50", "95")}
        answer.append(dict(signal=signal, entry=rows[0]["entry"], exit=rows[0]["exit"], common_gross_price_n=len(sample),
                           common_gross_plan_n=len(pay_sample), price_bp=price, gross_bp=gross,
                           gross_on_plan_sample_bp=pay_mean_gross, plan_bp=plan,
                           rights_effect_bp=gross - price if sample else None,
                           plan_effect_bp=plan - pay_mean_gross if pay_sample else None,
                           price_to_gross=sign_change(price, gross), gross_to_plan=sign_change(pay_mean_gross, plan), **levels))
    return answer


def comparison_metrics(outcomes, month):
    answer = []
    sample = [r for r in outcomes if r["gross_delta_bp"] is not None]
    pay_sample = [r for r in sample if r["plan_delta_bp"] is not None]
    settings = [
        ("DATES_EQUAL", [m for m in month if m["common_gross_price_n"]], [m for m in month if m["common_gross_plan_n"]],
         "gross_bp", "price_bp", "gross_on_plan_sample_bp", "plan_bp"),
        ("KEYS_EQUAL", sample, pay_sample, "gross_delta_bp", "price_delta_bp", "gross_delta_bp", "plan_delta_bp"),
    ]
    for key, group, plan_group, gross_col, price_col, matching_gross, plan_col in settings:
        gross, price = (mean([r[name] for r in group]) for name in (gross_col, price_col))
        plan_gross, plan = (mean([r[name] for r in plan_group]) for name in (matching_gross, plan_col))
        levels = {f"d{t}_bp": mean([r[f"gross_d{t}_bp"] for r in group]) for t in ("05", "50", "95")}
        answer.append(dict(weight=key, gross_price_keys=len(sample), gross_plan_keys=len(pay_sample),
                           gross_price_dates=len({r["signal"] for r in sample}), gross_plan_dates=len({r["signal"] for r in pay_sample}),
                           price_bp=price, gross_bp=gross, gross_on_plan_sample_bp=plan_gross, plan_bp=plan,
                           rights_effect_bp=gross - price if group else None,
                           plan_effect_bp=plan - plan_gross if plan_group else None, **levels))
    return answer


def full_weights(bounds, month):
    need(len(bounds) == PAIR_COUNT, "bounds", "FULL_CALENDAR_KEY_COUNT")
    known = [r["lo_bp"] for r in bounds if r["status"] == "CONDITIONAL"]
    missing = [r for r in bounds if r["status"] == U]
    subtotal = sum(known, Fraction(0))
    n = len(known)
    dates_mean = mean([r["gross_bp"] for r in month if r["common_gross_price_n"]])
    known_mean = subtotal / n if n else None
    subtotal_mean = subtotal / PAIR_COUNT
    movement = subtotal_mean - known_mean if n else None
    rows = [
        ("KNOWN_EQUAL_DATES", n, "PER_DATE", dates_mean, dates_mean),
        ("KNOWN_EQUAL_KEYS", n, n, known_mean, known_mean),
        ("KNOWN_SUBTOTAL_AT_1_OVER_176", n, PAIR_COUNT, subtotal_mean, subtotal_mean),
        ("WEIGHT_CHANGE_ON_KNOWN_TERMS", n, PAIR_COUNT, movement, movement),
    ]
    for label, lo, hi in (("UNIVERSAL", "lo_bp", "hi_bp"), ("TIGHT", "tight_lo_bp", "tight_hi_bp")):
        a, b = (sum((r[field] for r in missing), Fraction(0)) / PAIR_COUNT for field in (lo, hi))
        rows.extend([(f"MISSING_SUBTOTAL_{label}", len(missing), PAIR_COUNT, a, b),
                     (f"FULL_{label}", PAIR_COUNT, PAIR_COUNT, subtotal_mean + a, subtotal_mean + b)])
    return [dict(estimate=label, keys=pop, normalization=divisor, lo_bp=a, hi_bp=b) for label, pop, divisor, a, b in rows]


def serialize(value):
    if isinstance(value, Fraction):
        return str(value)
    if value is None:
        return U
    if isinstance(value, dict):
        return {key: serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [serialize(item) for item in value]
    return value


def analyze(observations, forecasts, matrices):
    """Разобрать выданную панель; совместные матрицы в этом расчете не требуются"""
    try:
        folder = Path(observations)
        panel = panel_grid(folder)
        book = source_forecasts(Path(forecasts), panel)
        events, gaps = metadata(folder, panel)
        stitching, conflicts = stitches(panel)
        bounds, diagnostics, knots, timing = [], [], [], []
        for (signal, sid), pair in sorted(panel.items(), key=lambda row: (row[0][0], int(row[1]["ordinal"]))):
            if pair["status"] == "INCOMPLETE":
                continue
            b, calculation, candidates, dates = observe(pair, events[signal, sid], book, gaps[signal, sid], conflicts)
            bounds.append(b)
            diagnostics.append(calculation)
            knots.extend(candidates)
            timing.extend(dates)
        gap_summary = []
        for (signal, sid), same_key in sorted(gaps.items()):
            for day, entries in sorted(grouped(same_key, lambda r: r["date"]).items()):
                flags = sorted((r["kind"], r["reason"]) for r in entries)
                gap_summary.append(dict(signal=signal, security_id=sid, date=day, status=panel[signal, sid]["status"],
                                        kinds="|".join(k for k, _ in flags),
                                        reasons="|".join(f"{k}={r}" for k, r in flags)))
        months = by_signal(diagnostics)
        weights = full_weights(bounds, months)
        terms = Counter(row["payment_timing"] for row in timing)
        summary = dict(panel_keys=len(panel), complete_keys=len(bounds), incomplete_keys=len(panel) - len(bounds),
                       observed=sum(r["status"] == "CONDITIONAL" for r in bounds),
                       unknown=sum(r["status"] == U for r in bounds), shared_price_points=len(stitching),
                       shared_price_conflicts=sum(r["status"] == U for r in stitching),
                       basis_fallbacks=sum(r["refinement"] == "UNIVERSAL_ONLY" for r in bounds),
                       events_with_complete_horizon=len(timing), events_entry=sum(r["boundary"] == "ENTRY" for r in timing),
                       events_exit=sum(r["boundary"] == "EXIT" for r in timing), temporal_counts=dict(terms),
                       rights_flips_rows=sum(r["price_to_gross"] == "FLIP" for r in diagnostics),
                       plan_flips_rows=sum(r["gross_to_plan"] == "FLIP" for r in diagnostics),
                       rights_score_changes=sum(r["gross_delta_bp"] is not None
                                                and r["price_delta_bp"] != r["gross_delta_bp"] for r in diagnostics),
                       plan_score_changes=sum(r["plan_delta_bp"] is not None
                                              and r["gross_delta_bp"] != r["plan_delta_bp"] for r in diagnostics),
                       rights_flips_dates=sum(r["price_to_gross"] == "FLIP" for r in months),
                       plan_flips_dates=sum(r["gross_to_plan"] == "FLIP" for r in months),
                       actual_payment=U, actual_spendability=U, forecast_release_at_utc=U)
        return serialize(dict(status="OK", rows=bounds, issues=[], summary=summary, tables=dict(outcomes=diagnostics,
                              extrema=knots, right_timing=timing, stitches=stitching, gaps=gap_summary,
                              comparison_by_signal=months, comparison_means=comparison_metrics(diagnostics, months),
                              sample_weights=weights)))
    except Issue as err:
        return dict(status="STOP", rows=[], issues=[err.row], summary={}, tables={})
