"""Сводка условных месячных проверок без публикации сумм по датам и выпускам"""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import chain, combinations, groupby

from r129.results.sol_2.api import lots
from r130.results.sol_3.api import DELAYS, DETAILS, FIELDS, UNKNOWN, measure


MODES = ("V16", "C16")
CAPITAL = 100_000
MIN_SECURITIES = 5
COMPARISON_FIELDS = ("selected_only_this_mode", "positive_only_this_mode", "shared_positive_quantity_changed")


def _read_frame(frames):
    frame = next(frames, None)
    if frame is None:
        raise ValueError("accounts: MISSING_MONTH")
    return frame


def _month_status(selected, counts):
    if counts["amount_known"]:
        return "OBSERVED_AMOUNT"
    if counts["amount_unknown"]:
        return "UNKNOWN_AMOUNT"
    if counts["positive"]:
        return "NO_OBSERVED_CASH_RIGHT"
    if counts["missing"]:
        return "UNKNOWN_QUANTITY"
    return "NO_POSITIVE_QUANTITY" if selected else "EMPTY_SELECTION"


def collect(selections, frames, sessions):
    """Замораживает веса каждого сигнала до чтения соответствующего кадра"""
    selections = iter(selections)
    frames = iter(frames)
    choice = next(selections)
    frame = _read_frame(frames)
    rows = []
    values = {}
    for next_choice in chain(selections, (None,)):
        following = _read_frame(frames) if next_choice is not None else None
        signal, weights = choice
        chosen = {mode: {ticker for ticker, w in weights[mode].items() if w > 0} for mode in MODES}
        quantities_by_mode = {
            mode: {ticker: entry["quantity"] for ticker, entry in lots(signal, weights[mode], frame).items()}
            for mode in MODES
        }
        positive = {
            mode: {ticker: q for ticker, q in quantities.items() if q is not None and q > 0}
            for mode, quantities in quantities_by_mode.items()
        }
        common = positive[MODES[0]].keys() & positive[MODES[1]].keys()
        changed = sum(positive[MODES[0]][ticker] != positive[MODES[1]][ticker] for ticker in common)
        for mode, other in (MODES, MODES[::-1]):
            quantities = quantities_by_mode[mode]
            selected = len(chosen[mode])
            counts, claims, decision = measure(signal, quantities, frame, following, sessions)
            row = {
                "signal": signal["day"], "end": frame["day"], "mode": mode,
                "shared_session": following["span"][1] if following is not None else UNKNOWN,
                "selected": selected, "status": _month_status(selected, counts),
                **counts,
                "selected_only_this_mode": len(chosen[mode] - chosen[other]),
                "positive_only_this_mode": len(positive[mode].keys() - positive[other].keys()),
                "shared_positive_quantity_changed": changed,
            }
            amounts = {name: {} for name in ("plan_known", "term_unknown", *DELAYS)}
            right_censored = Counter()
            for claim in claims:
                status = claim.status(decision, 0)
                key = signal["day"], claim.security_id, claim.day
                if claim.amount is not None:
                    name = "term_unknown" if status == "unknown" else "plan_known"
                    amounts[name][key] = claim.amount
                for delay in DELAYS:
                    projected = claim.status(decision, delay)
                    field = f"{projected}_d{delay}"
                    row[field] = row.get(field, 0) + 1
                    if projected == "pending" and claim.amount is not None:
                        amounts[delay][key] = claim.amount
                    if claim.after_window or (claim.first_index is not None
                                                and claim.first_index + delay >= len(sessions.days)):
                        right_censored[delay] += 1
            for delay in DELAYS:
                row[f"right_censored_d{delay}"] = right_censored[delay]
                for status in ("elapsed", "pending", "unknown"):
                    row.setdefault(f"{status}_d{delay}", 0)
            # Порядок полей остается одинаковым и у пустых месяцев
            stable = {k: row[k] for k in (
                "signal", "end", "mode", "shared_session", "selected", "status",
                *FIELDS, *DETAILS, *COMPARISON_FIELDS,
                *(f"{status}_d{delay}" for delay in DELAYS
                  for status in ("elapsed", "pending", "unknown", "right_censored")),
            )}
            rows.append(stable)
            values[(mode, signal["day"])] = amounts
        choice, frame = next_choice, following
    if next(frames, None) is not None:
        raise ValueError("accounts: EXTRA_MONTH")
    return rows, values


def _boundary(row):
    return dict(signal=row["signal"], end=row["end"]) if row is not None else None


def coverage(rows, predicate):
    good = [row for row in rows if predicate(row)]
    first = good[0] if good else None
    gaps = [row for row in rows if not predicate(row)]
    first_break = next((row for row in gaps if first is not None and row["end"] > first["end"]), None)
    runs = [list(group) for ready, group in groupby(rows, predicate) if ready]
    longest = max(runs, key=len, default=[])
    years = Counter(row["end"][:4] for row in good)
    return dict(
        eligible=len(good), months=len(rows), first=_boundary(first),
        first_gap=_boundary(gaps[0]) if gaps else None, first_gap_after_first=_boundary(first_break),
        longest=(dict(first=_boundary(longest[0]), last=_boundary(longest[-1]), months=len(longest))
                 if longest else None),
        years_with_12=[year for year, n in sorted(years.items()) if n == 12],
    )


def _contrast(*terms):
    support = defaultdict(Fraction)
    for coefficient, amounts in terms:
        for key, amount in amounts.items():
            support[key] += coefficient * amount
    return {key[1] for key, value in support.items() if value}


def _well_supported(columns):
    """Проверяет и суммы, и их доступные прямые разности"""
    checks = [_contrast((1, v)) for v in columns.values()]
    for left, right in combinations(columns.values(), 2):
        checks.append(_contrast((1, left), (-1, right)))
    for earlier, later in combinations(DELAYS, 2):
        checks.append(_contrast(
            (1, columns["V16", later]), (-1, columns["V16", earlier]),
            (-1, columns["C16", later]), (1, columns["C16", earlier]),
        ))
    return all(not group or len(group) >= MIN_SECURITIES for group in checks)


def _mean_usd(amounts, n):
    return round(sum(amounts.values(), Fraction()) / n)


def summarize(rows, values):
    selections = {mode: [r for r in rows if r["mode"] == mode] for mode in MODES}
    eligible = [{r["signal"] for r in selected if r["amount_and_plan_known"]} for selected in selections.values()]
    paired = sorted(set.intersection(*eligible))
    columns = {}
    for mode in MODES:
        for name in ("plan_known", "term_unknown", *DELAYS):
            columns[mode, name] = {
                key: amount for day in paired for key, amount in values[mode, day][name].items()
            }
    release = bool(paired) and _well_supported(columns)
    report = {}
    for mode, selected in selections.items():
        base = dict(
            totals={k: sum(row[k] for row in selected) for k in (*FIELDS, *DETAILS, "selected", *COMPARISON_FIELDS)},
            months_by_status=dict(Counter(row["status"] for row in selected)),
            months_no_amount=sum(not row["amount_known"] for row in selected),
            coverage={
                "positive_quantity": coverage(selected, lambda row: row["positive"] > 0),
                "known_amount": coverage(selected, lambda row: row["amount_known"] > 0),
                "amount_and_plan": coverage(selected, lambda row: row["amount_and_plan_known"] > 0),
            },
            mean_known_plan_usd=_mean_usd(columns[mode, "plan_known"], len(paired)) if release else None,
            mean_known_amount_unknown_term_usd=(
                _mean_usd(columns[mode, "term_unknown"], len(paired))
                if release and columns[mode, "term_unknown"] else None
            ),
            delay={},
        )
        for delay in DELAYS:
            dates = [r["signal"] for r in selected if (
                sum(values[mode, r["signal"]][delay].values()) != sum(values[mode, r["signal"]][0].values())
            )]
            avg = _mean_usd(columns[mode, delay], len(paired)) if release else None
            base["delay"][str(delay)] = dict(
                pending=sum(row[f"pending_d{delay}"] for row in selected),
                elapsed=sum(row[f"elapsed_d{delay}"] for row in selected),
                right_censored=sum(row[f"right_censored_d{delay}"] for row in selected),
                dates_amount_changed_vs_0=len(dates),
                first_signal_amount_changed_vs_0=dates[0] if dates else None,
                paired_mean_premature_usd=avg,
                paired_mean_premature_bp=(f"{avg // 10}.{avg % 10}" if avg is not None else None),
            )
        report[mode] = base
    selected_changed = {r["signal"] for r in rows if r["selected_only_this_mode"]}
    positives_changed = {r["signal"] for r in rows
                         if r["positive_only_this_mode"] or r["shared_positive_quantity_changed"]}
    return dict(
        modes=report, signals=len(selections[MODES[0]]), capital_per_signal_usd=CAPITAL,
        dates_selected_composition_changed=len(selected_changed),
        dates_positive_positions_or_quantities_changed=len(positives_changed),
        paired_monetary_signals=len(paired), monetary_status="PUBLISHED_ROUNDED" if release else UNKNOWN,
        actual_receipt=UNKNOWN, spendable=UNKNOWN, execution="STOP",
    )
