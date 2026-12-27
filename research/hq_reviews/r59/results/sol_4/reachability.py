"""Достижимость ценовых зависимостей по отдельным выпускам"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction


STRESS_BP = (0, 1, 5, 10, 25)


@dataclass(frozen=True)
class Gate:
    status: str
    signal: str
    date: str
    reason: str


@dataclass(frozen=True)
class Witness:
    rule: str
    row: dict
    gate: Gate | None = None
    settlement: str = ""
    release: str = ""


@dataclass
class Position:
    entry: Witness | None = None
    zero: Witness | None = None
    buy_refusal: Witness | None = None
    gate: Gate | None = None
    next_signal_stop: Gate | None = None
    active_mark_gate: Gate | None = None


def signed_margin(row, adverse_bp):
    price = int(row["execution_cents"])
    limit = int(row["sell_limit_cents"])
    return Fraction(price * (10000 - adverse_bp), 10000) - limit


def sale_release(row, settlements):
    day = row["execution"]
    calendar = settlements.get(day, {})
    settlement, release = (calendar.get(name, "") for name in (
        "settlement_t_plus_2", "first_open_strictly_after",
    ))
    if settlement in ("", "UNKNOWN", "NOT_WITHIN_WINDOW") or release in ("", "UNKNOWN", "NOT_WITHIN_WINDOW"):
        return "", ""
    if not day < settlement < release:
        raise ValueError(f"{day}/settlement: несогласованная последовательность дат")
    return settlement, release


def leading_gate(state, current_signal=None):
    stop = state.next_signal_stop
    if stop and stop.signal == current_signal:
        stop = None
    return min(
        (gate for gate in (state.active_mark_gate, state.gate, stop) if gate),
        key=lambda gate: gate.date, default=None,
    )


def remember_gate(state, row, status, date, reason):
    gate = Gate(status, row["signal"], date, reason)
    if status == "STOP":
        if state.next_signal_stop is None:
            state.next_signal_stop = gate
    elif state.gate is None:
        state.gate = gate


def check_active(state, row):
    buy_status = row["buy_status"]
    if buy_status == "PASS":
        state.entry = Witness("ADMITTED_ENTRY", row)
        state.zero = None
        state.buy_refusal = None
        state.gate = None
        state.next_signal_stop = None
        return "ENTRY_POSSIBLE"
    if buy_status == "LIMIT_FAIL":
        if state.entry is None:
            state.buy_refusal = Witness("ENTRY_OUTSIDE_LIMIT", row)
        return "BUY_LIMIT_FAIL" if state.entry is None else "PREVIOUS_POSITION_POSSIBLE"
    if buy_status != "UNKNOWN":
        raise ValueError(f'{row["signal"]}/{row["security_id"]}: неизвестный статус покупки {buy_status}')
    if row.get("mark_issue") and state.active_mark_gate is None:
        state.active_mark_gate = Gate("UNKNOWN", row["signal"], row["signal"], "ACTIVE_SIGNAL_MARK_UNKNOWN")
    new_entry_depends_on_price = state.entry is None
    if new_entry_depends_on_price:
        state.entry = Witness("ENTRY_DEPENDS_ON_SOURCE", row)
    if new_entry_depends_on_price or row.get("close_issue") or row.get("mark_issue"):
        source_day = row["signal"] if row.get("mark_issue") else row["execution"]
        remember_gate(state, row, "UNKNOWN", source_day, "BUY_PRICE_OR_MARK_UNKNOWN")
    return "UNKNOWN_ENTRY"


def check_old(state, row, settlements, adverse_bp):
    if state.entry is None:
        return "ZERO_BEFORE_SIGNAL", None
    status = row["sell_status"]
    if status == "UNKNOWN":
        source_day = row["signal"] if row.get("mark_issue") else row["execution"]
        remember_gate(state, row, "UNKNOWN", source_day, "SELL_PRICE_OR_MARK_UNKNOWN")
        return "UNKNOWN_EXIT_PRICE", None
    if status not in ("PASS", "LIMIT_FAIL"):
        raise ValueError(f'{row["signal"]}/{row["security_id"]}: неизвестный статус продажи {status}')
    baseline_margin = signed_margin(row, 0)
    if (baseline_margin >= 0) != (status == "PASS"):
        raise ValueError(f'{row["signal"]}/{row["security_id"]}: цена и статус продажи расходятся')
    if signed_margin(row, adverse_bp) < 0:
        remember_gate(state, row, "STOP", row["execution"], "REQUIRED_EXIT_LIMIT_FAIL")
        return "STOP_AT_NEXT_SIGNAL_IF_HELD", None
    settlement, release = sale_release(row, settlements)
    if not release:
        remember_gate(state, row, "UNKNOWN", row["execution"], "T_PLUS_2_RELEASE_UNKNOWN")
        return "UNKNOWN_EXIT_SETTLEMENT", None
    state.zero = Witness("FULL_EXIT_AT_KNOWN_CLOSE", row, leading_gate(state), settlement, release)
    state.entry = None
    state.gate = None
    state.next_signal_stop = None
    return "CONDITIONAL_EXIT" if state.zero.gate else "EXIT_PROVED", state.zero


def gate_columns(gate):
    return {
        "previous_gate_status": gate.status if gate else "",
        "previous_gate_signal": gate.signal if gate else "",
        "previous_gate_date": gate.date if gate else "",
        "previous_gate_reason": gate.reason if gate else "",
    }


def witness_columns(witness):
    row = witness.row if witness else {}
    rule = witness.rule if witness else "INITIAL_ZERO"
    side = "sell" if rule == "FULL_EXIT_AT_KNOWN_CLOSE" else "buy"
    return {
        "witness_rule": rule,
        "witness_signal": row.get("signal", ""),
        "witness_session": row.get("execution", ""),
        "witness_mark_cents": row.get("mark_cents", ""),
        "witness_price_cents": row.get("execution_cents", ""),
        "witness_limit_cents": row.get(f"{side}_limit_cents", ""),
        "witness_release": witness.release if witness else "",
    }


def gap_result(gap, row, state):
    source_date = gap.get("first_possible_date") or gap["date"]
    active_mark = gap["cohort"] == "ACTIVE" and bool(gap.get("signal_mark_issue"))
    requires = state.entry is not None or active_mark
    witness = state.entry if requires else state.zero or state.buy_refusal
    effective = leading_gate(state, gap["signal"]) if requires else None
    prior = (effective or state.next_signal_stop) if requires else (witness.gate if witness else None)
    if not requires:
        applicability = "ZERO_AFTER_EXIT" if state.zero else "ZERO_WITHOUT_ENTRY"
    elif effective and effective.status == "STOP":
        applicability = "AFTER_REQUIRED_EXIT_STOP"
    elif effective and effective.status == "UNKNOWN" and effective.date < source_date:
        applicability = "AFTER_EARLIER_UNKNOWN"
    elif active_mark:
        applicability = "NEEDED_FOR_ACTIVE_MARK"
    else:
        applicability = "NEEDED_IF_HELD"
    if requires and applicability.startswith("NEEDED"):
        remember_gate(state, row, "UNKNOWN", source_date, gap.get("first_source") or "CLOSE")
    return {
        **gap,
        "symbol": row["symbol"],
        "requires_source_if_held": "YES" if requires else "NO",
        "requires_active_mark": "YES" if active_mark else "NO",
        "applicability": applicability,
        **witness_columns(witness),
        "reentry_limit_fail_session": state.buy_refusal.row["execution"] if state.buy_refusal else "",
        **gate_columns(prior),
    }


def trace_result(row, state, action, adverse_bp):
    witness = state.entry if state.entry else state.zero or state.buy_refusal
    gate = leading_gate(state) if state.entry else (witness.gate if witness else None)
    return {
        **{name: row[name] for name in ("signal", "execution", "security_id", "symbol", "cohort")},
        "status": action,
        "possible_position": "YES" if state.entry else "NO",
        "buy_status": row["buy_status"],
        "sell_status": row["sell_status"],
        "execution_cents": row.get("execution_cents", ""),
        "sell_limit_cents": row.get("sell_limit_cents", ""),
        "sell_margin_cents_at_zero": row.get("sell_margin_cents", ""),
        "sell_margin_cents_stressed": signed_margin(row, adverse_bp) if row["sell_status"] != "UNKNOWN" else "",
        **witness_columns(witness),
        **gate_columns(gate),
    }


def evaluate(limits, gap_groups, settlements, adverse_bp):
    positions, classified, trace, exits = {}, [], [], []
    for row in limits:
        security = row["security_id"]
        state = positions.setdefault(security, Position())
        if row["cohort"] == "ACTIVE":
            action = check_active(state, row)
        elif row["cohort"] == "OLD":
            action, proof = check_old(state, row, settlements, adverse_bp)
            if proof is not None:
                exits.append(proof)
        else:
            raise ValueError(f'{row["signal"]}/{security}: неизвестный тип выпуска')
        trace.append(trace_result(row, state, action, adverse_bp))
        for gap in gap_groups.get((row["signal"], security), ()):
            classified.append(gap_result(gap, row, state))
    classified.sort(key=lambda row: (row["date"], row["security_id"], row["signal"]))
    return classified, trace, exits


def exit_result(witness):
    row = witness.row
    close = int(row["execution_cents"])
    slack = int(row["sell_margin_cents"])
    if slack != signed_margin(row, 0):
        raise ValueError(f'{row["signal"]}/{row["security_id"]}: запас продажи расходится с ценой')
    max_bp = Fraction(10000 * slack, close)
    return {
        "signal": row["signal"],
        "execution": row["execution"],
        "security_id": row["security_id"],
        "symbol": row["symbol"],
        "mark_cents": row["mark_cents"],
        "price_cents": close,
        "limit_cents": row["sell_limit_cents"],
        "max_adverse_cents_inclusive": slack,
        "first_failing_whole_cent": slack + 1,
        "max_adverse_bp_inclusive": max_bp,
        "first_failing_whole_bp": max_bp.numerator // max_bp.denominator + 1,
        "settlement_t_plus_2": witness.settlement,
        "release_strictly_after": witness.release,
        "status": "CONDITIONAL_AFTER_GATE" if witness.gate else "PROVED_IN_SCOPE",
        **gate_columns(witness.gate),
    }


def gap_key(row):
    return "/".join((row["signal"], row["date"], row["security_id"]))


def queue_rows(gaps):
    selected = [gap for gap in gaps if gap["applicability"].startswith("NEEDED")]
    selected.sort(key=lambda gap: (gap.get("first_possible_date") or gap["date"], gap["security_id"]))
    return [{
        "rank": rank,
        "date": gap.get("first_possible_date") or gap["date"],
        "gap_key": gap_key(gap),
        "symbol": gap["symbol"],
        "condition": gap["applicability"],
        "source_status": gap["status"],
        "reason": gap.get("close_issue", "") or gap.get("execution_issue", "") or gap.get("signal_mark_issue", ""),
        "required_repairs": gap.get("required_repairs", ""),
        "entry_session_witness": gap["witness_session"],
    } for rank, gap in enumerate(selected, 1)]


def reachability_tables(limits, gaps, settlements):
    """Таблица ценовых условий по выпускам"""
    ordered = sorted(limits, key=lambda row: (row["signal"], row["security_id"]))
    known = {(row["signal"], row["security_id"]): row for row in ordered}
    if len(known) != len(ordered):
        raise ValueError("Повтор ключа сигнал и выпуск")
    gap_groups = defaultdict(list)
    keys = set()
    for gap in sorted(gaps, key=lambda row: (row["date"], row["security_id"], row["signal"])):
        key = (gap["signal"], gap["security_id"])
        if gap_key(gap) in keys or key not in known or gap["cohort"] != known[key]["cohort"]:
            raise ValueError(f"{gap_key(gap)}: несогласованный ключ ценового пробела")
        keys.add(gap_key(gap))
        gap_groups[key].append(gap)

    baseline, trace, exits = evaluate(ordered, gap_groups, settlements, 0)
    dependencies = {gap_key(row) for row in baseline if row["requires_source_if_held"] == "YES"}
    baseline_status = {gap_key(row): row["applicability"] for row in baseline}
    baseline_exit_keys = {(w.row["signal"], w.row["security_id"]) for w in exits}
    summaries = []
    for bp in STRESS_BP:
        classified, stressed_trace, sold = evaluate(ordered, gap_groups, settlements, bp) if bp else (baseline, trace, exits)
        needed = {gap_key(row) for row in classified if row["requires_source_if_held"] == "YES"}
        sold_keys = {(proof.row["signal"], proof.row["security_id"]) for proof in sold}
        summaries.append({
            "adverse_sell_bp": bp,
            "gap_keys": len(classified),
            "zero_position_gaps": len(classified) - len(needed),
            "zero_after_exit_gaps": sum(row["applicability"] == "ZERO_AFTER_EXIT" for row in classified),
            "zero_without_entry_gaps": sum(row["applicability"] == "ZERO_WITHOUT_ENTRY" for row in classified),
            "position_dependent_gaps": len(needed),
            "immediate_source_checks": len(queue_rows(classified)),
            "new_dependency_keys": "|".join(sorted(needed - dependencies)),
            "removed_dependency_keys": "|".join(sorted(dependencies - needed)),
            "changed_applicability_keys": "|".join(sorted(
                gap_key(row) for row in classified if row["applicability"] != baseline_status[gap_key(row)]
            )),
            "full_exits_proved": len(sold),
            "exits_after_earlier_gate": sum(witness.gate is not None for witness in sold),
            "changed_exit_keys": "|".join("/".join(key) for key in sorted(sold_keys ^ baseline_exit_keys)),
            "required_exit_limit_fails": sum(row["status"] == "STOP_AT_NEXT_SIGNAL_IF_HELD" for row in stressed_trace),
        })
    return {
        "gap_reachability.csv": baseline,
        "exit_trace.csv": trace,
        "exit_proofs.csv": [exit_result(witness) for witness in exits],
        "stress_summary.csv": summaries,
        "source_queue.csv": queue_rows(baseline),
    }
