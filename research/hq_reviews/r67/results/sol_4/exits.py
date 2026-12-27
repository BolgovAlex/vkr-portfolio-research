"""Статическая проверка ценовых условий выхода после выбытия"""

from collections import defaultdict
from datetime import date
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


PFE = "CUSIP.717081103"
MAX_SHIFT = Fraction(1, 100)

HQ = Path(__file__).resolve().parents[3]
spec = spec_from_file_location("r67_static_market_rules", HQ / "r58/results/sol_4/adapter.py")
if spec is None or spec.loader is None:
    raise ImportError("r58/results/sol_4/adapter.py")
rules = module_from_spec(spec)
spec.loader.exec_module(rules)


class SourceIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def exact(value):
    if isinstance(value, Fraction):
        return str(value)
    return value


def exact_row(row):
    return {key: exact(value) for key, value in row.items()}


def iso(value, key):
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as exc:
        raise SourceIssue("STOP", key, "INVALID_DATE") from exc
    return value


def index(rows, name, fields):
    found = {}
    for row in rows:
        try:
            values = tuple(row[field] for field in fields)
        except KeyError as exc:
            raise SourceIssue("STOP", name, "MISSING_KEY_FIELD") from exc
        key = f"{name}/{'/'.join(str(value) for value in values)}"
        if not all(isinstance(value, str) and value for value in values):
            raise SourceIssue("STOP", key, "INVALID_KEY")
        if values in found:
            raise SourceIssue("STOP", key, "DUPLICATE_KEY")
        found[values] = row
    return found


def calendar(windows, closes, settlements):
    dates = set()
    for signal, day, _ in closes:
        dates.add(iso(day, f"closes.csv/{signal}/{day}"))
    for (day,) in settlements:
        dates.add(iso(day, f"settlements.csv/{day}"))
    grid = {}
    for (signal,), row in sorted(windows.items()):
        key = f"windows.csv/{signal}"
        iso(signal, key)
        first = iso(row.get("execution"), f"{key}/execution")
        end = iso(row.get("end"), f"{key}/end")
        if not signal < first <= end:
            raise SourceIssue("STOP", key, "INVALID_WINDOW_DATES")
        days = tuple(sorted(day for day in dates if first <= day <= end))
        expected = row.get("sessions")
        if not days or days[0] != first or days[-1] != end or (expected is not None and str(len(days)) != expected):
            raise SourceIssue("UNKNOWN", key, "TRADING_SESSIONS_UNAVAILABLE")
        grid[signal] = days
    return grid


def membership_episodes(universe, signals):
    history = defaultdict(dict)
    for (signal, security), row in universe.items():
        key = f"universe.csv/{signal}/{security}"
        if signal not in signals or row.get("active") not in {"0", "1"}:
            raise SourceIssue("STOP", key, "INVALID_MEMBERSHIP")
        history[security][signal] = row["active"]
    for security, status in sorted(history.items()):
        last_active = None
        inactive = []
        for signal in signals:
            if status.get(signal) == "1":
                if inactive:
                    yield security, last_active, tuple(inactive), signal
                    inactive = []
                last_active = signal
            elif last_active is not None:
                inactive.append(signal)
        if inactive:
            yield security, last_active, tuple(inactive), None


def read_price(parser, row, key):
    try:
        return parser(row, key), None
    except rules.MarketIssue as exc:
        return None, (exc.status, exc.key, exc.reason)


def settlement_terms(day, settlements):
    row = settlements.get((day,), {})
    t2, release = (row.get(field) for field in ("settlement_t_plus_2", "first_open_strictly_after"))
    if not t2 or not release or "UNKNOWN" in (t2, release):
        return "UNKNOWN", None, None
    key = f"settlements.csv/{day}"
    if not day < iso(t2, f"{key}/settlement_t_plus_2") < iso(release, f"{key}/first_open_strictly_after"):
        raise SourceIssue("STOP", key, "INVALID_SETTLEMENT_ORDER")
    return "MODEL", t2, release


def attempt(security, signal, days, membership, marks, closes, execution, settlements):
    first = days[0]
    key = signal, first, security
    required = []
    if (signal, security) not in membership:
        required.append(("UNKNOWN", f"universe.csv/{signal}/{security}", "HISTORICAL_MEMBERSHIP_MISSING", signal))
    mark, issue = read_price(rules.mark_cents, marks.get((signal, security)), f"marks.csv/{signal}/{security}")
    if issue is not None:
        required.append((*issue, signal))
    close, issue = read_price(rules.close_cents, closes.get(key), f"closes.csv/{signal}/{first}/{security}")
    if issue is not None:
        required.append((*issue, first))
    execution_price, issue = read_price(rules.close_cents, execution.get(key), f"execution.csv/{signal}/{first}/{security}")
    if issue is not None:
        required.append((*issue, first))
    if close is not None and execution_price is not None and close != execution_price:
        raise SourceIssue("STOP", f"execution.csv/{signal}/{first}/{security}", "CLOSE_EXECUTION_PRICE_CONFLICT")

    gap = None
    for day in days[1:]:
        _, issue = read_price(rules.close_cents, closes.get((signal, day, security)), f"closes.csv/{signal}/{day}/{security}")
        if issue is not None:
            gap = (*issue, day)
            break

    limit = rules.limits_for_mark(mark)[1] if mark is not None else None
    cap = Fraction(execution_price - limit, execution_price) if not required and execution_price is not None and limit is not None else None
    terms, t2, release = settlement_terms(first, settlements)
    blocker = required[0] if required else None
    return {
        "security_id": security, "signal": signal, "date": first, "mark_cents": mark,
        "execution_cents": execution_price, "close_cents": close, "sell_limit_cents": limit,
        "passes_at_zero": cap >= 0 if cap is not None else None,
        "max_shift_inclusive_fraction": cap,
        "max_shift_inclusive_pct": cap * 100 if cap is not None else None,
        "max_shift_inclusive_bp": cap * 10_000 if cap is not None else None,
        "first_failing_cent_drop": execution_price - limit + 1
        if cap is not None and cap >= 0 and execution_price is not None and limit is not None else None,
        "price_status": "STOP" if any(item[0] == "STOP" for item in required) else "UNKNOWN" if required else "OK",
        "first_required_missing_date": blocker[3] if blocker else None,
        "first_required_missing_key": blocker[1] if blocker else None,
        "first_required_reason": blocker[2] if blocker else None,
        "required_issues": " | ".join(f"{date_}/{status_}/{key_}/{reason_}" for status_, key_, reason_, date_ in required),
        "following_mark_gap_date": gap[3] if gap else None,
        "following_mark_gap_status": gap[0] if gap else None,
        "following_mark_gap_key": gap[1] if gap else None,
        "following_mark_gap_reason": gap[2] if gap else None,
        "settlement_status": terms, "settlement_t_plus_2": t2, "first_open_strictly_after": release,
        "actual_cash_available": "UNKNOWN",
    }


def terminal(attempts, shift, reentry):
    blocker = None
    for row in attempts:
        if row["price_status"] != "OK":
            if blocker is None:
                blocker = (row["price_status"], row["first_required_missing_date"], row["first_required_missing_key"])
            continue
        if shift <= row["max_shift_inclusive_fraction"]:
            if blocker is not None:
                return (*blocker, row["date"], None, None, None)
            return ("PRICE_CONDITION", None, None, row["date"], row["settlement_t_plus_2"],
                    row["first_open_strictly_after"], row["settlement_status"])
        if blocker is None and row["following_mark_gap_date"]:
            blocker = (row["following_mark_gap_status"], row["following_mark_gap_date"], row["following_mark_gap_key"])
    if blocker is not None:
        return (*blocker, None, None, None, None)
    return ("REENTERED" if reentry else "NO_PRICE_CONDITION", None, None, None, None, None, None)


def first_unknown_dependency(attempts):
    caps = []
    for row in attempts:
        if row["price_status"] != "OK":
            day, key = row["first_required_missing_date"], row["first_required_missing_key"]
            break
        caps.append(row["max_shift_inclusive_fraction"])
        if row["following_mark_gap_date"]:
            day, key = row["following_mark_gap_date"], row["following_mark_gap_key"]
            break
    else:
        return None, None, None, None
    peak = max(caps, default=Fraction(-1))
    return max(peak, Fraction(0)), peak < 0, day, key


def regimes(attempts, reentry):
    breaks = sorted({Fraction(0), MAX_SHIFT} | {
        row["max_shift_inclusive_fraction"] for row in attempts
        if row["max_shift_inclusive_fraction"] is not None and 0 <= row["max_shift_inclusive_fraction"] <= MAX_SHIFT
    })
    intervals = [(Fraction(0), Fraction(0), True, terminal(attempts, Fraction(0), reentry))]
    for lower, upper in zip(breaks, breaks[1:]):
        result = terminal(attempts, upper, reentry)
        if result == intervals[-1][3]:
            intervals[-1] = (intervals[-1][0], upper, intervals[-1][2], result)
        else:
            intervals.append((lower, upper, False, result))
    return intervals


def emit_episode(security, last_active, inactive, reentry, attempts):
    ranges = regimes(attempts, reentry)
    base = ranges[0][3]
    stressed = ranges[-1][3]
    cap, inclusive, gap_date, gap_key = first_unknown_dependency(attempts)
    scope = {
        "security_id": security, "last_active_signal": last_active, "first_inactive_signal": inactive[0],
        "last_inactive_signal": inactive[-1], "reentry_signal": reentry,
    }
    base_cap = next((row["max_shift_inclusive_pct"] for row in attempts
                     if base[0] == "PRICE_CONDITION" and row["date"] == base[3]), None)
    details = []
    for lower, upper, low_closed, result in ranges:
        status, blocked, target, first_pass, t2, release, settlement_status = result
        details.append(exact_row({
            **scope, "lower_shift_fraction": lower, "upper_shift_fraction": upper,
            "lower_closed": low_closed, "upper_closed": True,
            "lower_shift_pct": lower * 100, "upper_shift_pct": upper * 100,
            "status": status, "first_dependency_date": blocked, "first_dependency_key": target,
            "first_admitted_exit_date": first_pass if status == "PRICE_CONDITION" else None,
            "later_candidate_after_blocker": first_pass if blocked is not None else None, "settlement_t_plus_2": t2,
            "first_open_strictly_after": release, "settlement_status": settlement_status,
        }))
    row = exact_row({
        **scope, "attempts": len(attempts), "base_status": base[0],
        "base_first_date": base[3] if base[0] == "PRICE_CONDITION" else None,
        "base_later_price_candidate_date": base[3] if base[1] is not None else None,
        "base_t_plus_2": base[4], "base_first_open": base[5],
        "one_pct_status": stressed[0], "one_pct_first_date": stressed[3] if stressed[0] == "PRICE_CONDITION" else None,
        "one_pct_later_price_candidate_date": stressed[3] if stressed[1] is not None else None,
        "one_pct_t_plus_2": stressed[4], "one_pct_first_open": stressed[5],
        "baseline_outcome_preserved_up_to_pct": ranges[0][1] * 100,
        "base_price_condition_cap_pct": base_cap,
        "unknown_dependency_threshold_fraction": cap,
        "unknown_dependency_threshold_pct": cap * 100 if cap is not None else None,
        "unknown_dependency_inclusive": inclusive,
        "unknown_dependency_in_stress_range": cap is not None and (cap < MAX_SHIFT or cap == MAX_SHIFT and inclusive),
        "first_potential_unknown_date": gap_date, "first_potential_unknown_key": gap_key,
    })
    return row, details


def exit_analysis(windows, universe, marks, closes, execution, settlements):
    """Проверяет ценовые условия для возможных остатков без создания заявок"""
    try:
        step = index(windows, "windows.csv", ("signal",))
        active = index(universe, "universe.csv", ("signal", "security_id"))
        signals = sorted(signal for (signal,) in step)
        if not signals or not active:
            raise SourceIssue("UNKNOWN", "windows.csv|universe.csv", "EXIT_SCOPE_UNAVAILABLE")
        marks_by_key = index(marks, "marks.csv", ("signal", "security_id"))
        quote_fields = "signal", "date", "security_id"
        close_by_key = index(closes, "closes.csv", quote_fields)
        execution_by_key = index(execution, "execution.csv", quote_fields)
        settlement_by_day = index(settlements, "settlements.csv", ("sale_date",))
        grid = calendar(step, close_by_key, settlement_by_day)
        for signal, day, security in execution_by_key:
            if signal not in grid or day != grid[signal][0]:
                raise SourceIssue("STOP", f"execution.csv/{signal}/{day}/{security}", "EXECUTION_DATE_CONFLICT")
        for signal, day, security in close_by_key:
            if signal not in grid or day not in grid[signal]:
                raise SourceIssue("STOP", f"closes.csv/{signal}/{day}/{security}", "MARK_DATE_CONFLICT")
        episode_rows, attempt_rows, regime_rows = [], [], []
        for security, last_active, inactive, reentry in membership_episodes(active, signals):
            checks = [attempt(security, signal, grid[signal], active, marks_by_key, close_by_key,
                              execution_by_key, settlement_by_day) for signal in inactive]
            episode, intervals = emit_episode(security, last_active, inactive, reentry, checks)
            episode_rows.append(episode)
            regime_rows.extend(intervals)
            attempt_rows.extend(exact_row({**row, "first_inactive_signal": inactive[0]}) for row in checks)
    except SourceIssue as exc:
        return {"status": exc.status, "issues": [{"key": exc.key, "reason": exc.reason}], "summary": {}, "rows": {}}

    changed = [row for row in episode_rows if (row["base_status"], row["base_first_date"]) !=
               (row["one_pct_status"], row["one_pct_first_date"])]
    summary = {
        "episodes": len(episode_rows), "attempts": len(attempt_rows),
        "reentries": sum(row["reentry_signal"] is not None for row in episode_rows),
        "first_pass_base": sum(row["base_status"] == "PRICE_CONDITION" for row in episode_rows),
        "first_pass_at_1pct": sum(row["one_pct_status"] == "PRICE_CONDITION" for row in episode_rows),
        "unknown_dependencies_inside": sum(bool(row["unknown_dependency_in_stress_range"]) for row in episode_rows),
        "first_date_changes_at_1pct": len(changed), "date_changes": changed,
        "pfe": [row for row in episode_rows if row["security_id"] == PFE],
    }
    return {
        "status": "OK", "issues": [], "summary": summary,
        "rows": {"exit_episodes.csv": episode_rows, "exit_attempts.csv": attempt_rows, "exit_regimes.csv": regime_rows},
    }
