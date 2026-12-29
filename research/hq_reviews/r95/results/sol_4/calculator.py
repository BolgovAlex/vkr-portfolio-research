"""Два независимых расчета над сохраненными снимками"""

from dataclasses import dataclass
from fractions import Fraction

from account import ARCHIVE, BP, RATES, CashLine, Drawdown, Issue, Totals, cash_bound, combined, drawdown, exact
from data import NUMBERS, BookInput, Packet


@dataclass(frozen=True)
class PacketStep:
    month: int
    packet: Packet | None
    prior: Totals | None
    flow: Totals | None
    flow_issue: Issue | None
    cash: CashLine | None
    cash_issue: Issue | None


def timing_issue(book: BookInput, month: int, packet: Packet, previous: Packet | None) -> Issue | None:
    official = book.months.get(month)
    if not packet.ends.contains(packet.execution) or (official is not None and official.ends != packet.ends):
        return Issue("STOP", f"PACKET_DATES_CONFLICT_{month:02d}")
    if previous is not None and previous.execution > packet.signal:
        return Issue("STOP", f"FUTURE_PACKET_IN_PREFIX_{month:02d}")
    return None


def cash_snapshot(book: BookInput, month: int, packet: Packet, prior: Totals | None,
                  issue: Issue | None) -> tuple[CashLine | None, Issue | None]:
    available, limits = packet.signal_cash, packet.limit_buy
    official = book.months.get(month)
    if issue is not None:
        return None, issue
    if available is None or limits is None or prior is None:
        return None, Issue("UNKNOWN", f"SIGNAL_CASH_OR_LIMIT_MISSING_{month:02d}")
    if limits < 0 or (official is not None and official.start_cash is not None and official.start_cash != available):
        return None, Issue("STOP", f"SIGNAL_CASH_OR_LIMIT_CONFLICT_{month:02d}")
    return CashLine(packet.signal, available, limits, prior), None


def packet_steps(book: BookInput) -> list[PacketStep]:
    """На сигнале текущая партия еще не входит в накопленные издержки"""

    total, previous, prior_issue = Totals(), None, None
    out = []
    for month in NUMBERS:
        packet = book.packets.get(month)
        if packet is None:
            issue = Issue("UNKNOWN", f"PACKET_MISSING_{month:02d}")
            step = PacketStep(month, None, total, None, issue, None, issue)
        else:
            time_issue = timing_issue(book, month, packet, previous)
            flow, flow_issue = packet.cost()
            if flow_issue is not None:
                flow_issue = Issue(flow_issue.status, f"{flow_issue.reason}_{month:02d}")
            flow_issue = combined(time_issue, flow_issue)
            snapshot, cash_issue = cash_snapshot(book, month, packet, total, combined(prior_issue, time_issue))
            step = PacketStep(month, packet, total, flow, flow_issue, snapshot, cash_issue)
            previous = packet
        out.append(step)
        prior_issue = combined(prior_issue, step.flow_issue)
        total = total.plus(step.flow) if prior_issue is None and total is not None and step.flow is not None else None
    return out


@dataclass(frozen=True)
class PricePath:
    values: dict[str, Fraction]
    first_nonpositive: str
    minimum: Fraction | None
    risk: Drawdown | None
    issue: Issue | None

    @property
    def growth(self) -> Fraction | None:
        if self.issue is not None or not self.values:
            return None
        return self.values[next(reversed(self.values))] / self.values[next(iter(self.values))]


def value_at_rates(book: BookInput, steps: list[PacketStep]) -> tuple[list[dict], dict[int, PricePath]]:
    problem = combined(book.valuation_issue(), book.costs_issue(), *(step.flow_issue for step in steps))
    if problem is not None:
        daily = [{"date": day, "archived_nav_usd_exact": exact(value), "status": problem.status,
                  "reason": problem.reason} for day, value in book.days.items()]
        return daily, {bp: PricePath({}, "", None, None, problem) for bp in RATES}

    flow_by_date = {s.packet.execution: s.flow for s in steps if s.packet is not None}
    levels = {bp: {} for bp in RATES}
    daily, total = [], Totals()
    for day, nav in book.days.items():
        flow = flow_by_date.get(day)
        if flow is not None:
            total = total.plus(flow)
        assert nav is not None
        for bp in RATES:
            levels[bp][day] = nav + total.correction(Fraction(bp, BP))
        daily.append({
            "date": day, "archived_nav_usd_exact": exact(nav), "status": "OK", "reason": "",
            "cumulative_buy_usd_exact": exact(total.buy), "cumulative_sell_usd_exact": exact(total.sell),
            "cumulative_archived_fee_usd_exact": exact(total.fees),
            **{f"nav_at_{bp}bp_usd_exact": exact(levels[bp][day]) for bp in RATES},
            **{f"positive_at_{bp}bp": int(levels[bp][day] > 0) for bp in RATES},
        })
    if levels[3] != book.days:
        issue = Issue("STOP", "DAILY_3BP_MISMATCH")
        return daily, {bp: PricePath({}, "", None, None, issue) for bp in RATES}
    paths = {}
    for bp, values in levels.items():
        first = next((day for day, value in values.items() if value <= 0), "")
        issue = Issue("STOP", "NONPOSITIVE_ADJUSTED_NAV") if first else None
        risk = None if issue else drawdown(list(values.items()))
        paths[bp] = PricePath(values, first, min(values.values()), risk, issue)
    return daily, paths


def fields(issue: Issue | None) -> dict[str, str]:
    return {"status": issue.status, "reason": issue.reason} if issue else {"status": "OK", "reason": ""}


def _cost_fields(step: PacketStep, rate: Fraction) -> dict[str, str]:
    if step.flow_issue is not None or step.flow is None:
        return {}
    flow = step.flow
    return {
        "recorded_buy_usd_exact": exact(flow.buy),
        "recorded_sell_usd_exact": exact(flow.sell),
        "recorded_gross_usd_exact": exact(flow.gross),
        "archived_buy_fee_usd_exact": exact(ARCHIVE * flow.buy),
        "archived_sell_fee_usd_exact": exact(ARCHIVE * flow.sell),
        "archived_total_fee_usd_exact": exact(flow.fees),
        "adjusted_buy_fee_usd_exact": exact(rate * flow.buy),
        "adjusted_sell_fee_usd_exact": exact(rate * flow.sell),
        "extra_buy_fee_usd_exact": exact((rate - ARCHIVE) * flow.buy),
        "extra_sell_fee_usd_exact": exact((rate - ARCHIVE) * flow.sell),
        "extra_total_fee_usd_exact": exact(-flow.correction(rate)),
    }


def _package_at_rate(step: PacketStep, bp: int, prior_break: str) -> dict:
    rate = Fraction(bp, BP)
    packet, line = step.packet, step.cash
    cash_issue, flow_issue = step.cash_issue, step.flow_issue
    margin = line.margin(rate) if line else None
    if cash_issue:
        local = cash_issue.status
    elif margin is not None and margin < 0:
        local = "DEFICIT"
    else:
        local = "COVERED"
    limit = packet.limit_buy if packet is not None else None
    signal = packet.signal if packet is not None else ""
    return {
        "month": step.month, "rate_bp": bp, "signal": signal, "execution": packet.execution if packet else "",
        "cash_check": local, "cash_reason": cash_issue.reason if cash_issue else "",
        "sequence_status": f"STATIC_ONLY_AFTER_{prior_break}" if prior_break else local,
        "flow_status": flow_issue.status if flow_issue else "OK",
        "flow_reason": flow_issue.reason if flow_issue else "",
        "submitted": packet.orders.submitted if packet else None, "recorded": packet.orders.recorded if packet else None,
        "missing": packet.orders.missing if packet else None, "spendability": "UNKNOWN",
        "signal_cash_usd_exact": exact(packet.signal_cash if packet else None),
        "prior_gross_usd_exact": exact(step.prior.gross if step.prior else None),
        "prior_archived_fee_usd_exact": exact(step.prior.fees if step.prior else None),
        "signal_correction_usd_exact": exact(step.prior.correction(rate) if step.prior else None),
        "adjusted_signal_cash_usd_exact": exact(line.available(rate) if line else None),
        "purchase_limits_usd_exact": exact(limit),
        "reserve_usd_exact": exact(limit * (1 + rate) if limit is not None and limit >= 0 else None),
        "margin_usd_exact": exact(margin),
        "margin_intercept_usd_exact": exact(line.intercept if line else None),
        "margin_slope_usd_exact": exact(line.slope if line else None),
        **_cost_fields(step, rate),
    }


def funding(book: BookInput, steps: list[PacketStep]) -> tuple[list[dict], list[dict], dict]:
    """Статические проверки по каждому снимку, даже после первого дефицита"""

    lines = [step.cash for step in steps if step.cash is not None]
    issue = combined(*(step.cash_issue for step in steps))
    bound = cash_bound(lines, complete=issue is None)
    if bound.kind == "UNKNOWN" and issue is not None and issue.status == "STOP":
        bound_status = "STOP"
    else:
        bound_status = bound.kind
    caps = {
        "year": book.year, "model": book.model, "bound_kind": bound_status,
        "rate_max_q": exact(bound.upper),
        "rate_max_bp": format(bound.upper * BP, ".12f") if bound.upper is not None else "",
        "upper_inclusive": 1 if bound.upper is not None else "",
        "binding_signals": "|".join(bound.binding),
        "binding_executions": "|".join(s.packet.execution for s in steps
                                       if s.packet is not None and s.packet.signal in bound.binding),
        "known_snapshots": len(lines), "spendability": "UNKNOWN",
        "reason": issue.reason if issue else "",
    }

    packet_rows, year_rows = [], []
    for bp in RATES:
        prior_break, local = "", []
        for step in steps:
            row = _package_at_rate(step, bp, prior_break)
            local.append(row)
            if not prior_break and row["cash_check"] != "COVERED":
                prior_break = row["cash_check"]
        first = next((r for r in local if r["cash_check"] != "COVERED"), None)
        deficit = next((r for r in local if r["cash_check"] == "DEFICIT"), None)
        known = [r for r in local if r["margin_usd_exact"] != ""]
        lowest = min(known, key=lambda r: Fraction(r["margin_usd_exact"]), default=None)
        at_bound = min((r for r in known if r["signal"] in bound.binding),
                       key=lambda r: Fraction(r["margin_usd_exact"]), default=None)
        result = "DEFICIT" if deficit is not None else issue.status if issue is not None else "ALL_COVERED"
        year_rows.append({
            "year": book.year, "model": book.model, "rate_bp": bp, "arithmetic_result": result,
            "first_issue": first["cash_check"] if first else "",
            "first_issue_month": first["month"] if first else "", "first_issue_signal": first["signal"] if first else "",
            "first_known_deficit_signal": deficit["signal"] if deficit else "",
            "first_known_deficit_execution": deficit["execution"] if deficit else "",
            "first_deficit_usd_exact": exact(-Fraction(deficit["margin_usd_exact"])) if deficit else "",
            "minimum_known_margin_usd_exact": lowest["margin_usd_exact"] if lowest else "",
            "minimum_known_margin_signal": lowest["signal"] if lowest else "",
            "margin_at_binding_usd_exact": at_bound["margin_usd_exact"] if at_bound else "",
            "margin_at_binding_signal": at_bound["signal"] if at_bound else "",
            "known_snapshots": len(known), "spendability": "UNKNOWN",
            "reason": issue.reason if issue else "",
        })
        packet_rows.extend({"year": book.year, "model": book.model, **item} for item in local)
    return packet_rows, year_rows, caps
