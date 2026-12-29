"""Расчет резерва до сигнала и границ на неизменных пакетах"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from cash_math import (
    BP_SCALE, CONTROL_BP, MAX_BP, MICRO_PER_USD, START_MICRO, Limit, Prior,
    adverse_cents, cent_limit, coefficient, event_grid, linear_limit,
)
from r98_archive import Book, Domain, Packet, require


@dataclass(frozen=True)
class PacketResult:
    packet: Packet
    prior: Prior
    limit: Limit
    continuous: Limit
    omitted_limit: Limit
    omitted_continuous: Limit

    @property
    def changed(self):
        return domain_key(self.limit) != domain_key(self.omitted_limit)

    @property
    def changed_continuous(self):
        return domain_key(self.continuous) != domain_key(self.omitted_continuous)


def domain_key(result):
    return result.status, result.bp


def analyze_book(book):
    future_signals = book.packets[:-1]
    points = event_grid(o.price_cents for p in future_signals for o in p.fills)
    weights = Counter()
    preceding = []
    results = []
    for packet in book.packets:
        confirmed = packet.prior_status == "PASS" and all(
            old.sale_cleared_before(packet.signal) for old in preceding
        )
        prior = Prior(tuple(sorted(weights.items())), confirmed)
        surplus = packet.surplus
        alternate = surplus + packet.omitted_reserve
        limit = cent_limit(prior, surplus, points)
        continuous = linear_limit(prior, surplus)
        results.append(PacketResult(
            packet, prior, limit, continuous,
            cent_limit(prior, alternate, points) if alternate != surplus else limit,
            linear_limit(prior, alternate) if alternate != surplus else continuous,
        ))
        for order in packet.fills:
            weights[order.price_cents] += coefficient(order.filled)
        preceding.append(packet)
    return results


def expenses(packet, bp):
    buy = sell = 0
    for order in packet.fills:
        extra = coefficient(order.filled) * adverse_cents(order.price_cents, bp)
        if order.filled > 0:
            buy += extra
        else:
            sell += extra
    return buy, sell


def cash_status(surplus, prior):
    if surplus < 0:
        return "FAIL"
    if prior is None:
        return "UNKNOWN"
    return "PASS" if prior <= surplus else "FAIL"


def check_controls(book, results):
    for bp in CONTROL_BP:
        for result in results:
            packet = result.packet
            label = f"{book.year}/{book.model}/{packet.month}, {bp} bp"
            control = book.controls[packet.month, bp]
            extra = expenses(packet, bp)
            require(extra == (control.buy, control.sell), f"Расход текущей партии {label}")
            prior = result.prior.expense(bp) if result.prior.confirmed else None
            if prior is not None:
                require(
                    (prior, packet.surplus - prior) == (control.prior, control.slack),
                    f"Денежный контроль {label}",
                )
            require(cash_status(packet.surplus, prior) == control.cash_status, f"Статус кассы {label}")


def obstacle(book, bp):
    """Первая дата и все основания остановки на ней"""
    events = []
    for packet in book.packets:
        control = book.controls[packet.month, bp]
        for kind, day, status in (
            ("CASH", packet.signal, control.cash_status),
            ("PRICE", packet.execution, control.limit_status),
        ):
            if status != "PASS":
                events.append((day, f"{kind}_{status}", packet.month))
    if not events:
        return None, ()
    first = min(day for day, _, _ in events)
    return first, tuple((reason, month) for day, reason, month in sorted(events) if day == first)


def intersection(domains):
    if any(d.status == "EMPTY" for d in domains):
        return Domain("EMPTY", None)
    if any(d.status == "UNKNOWN" for d in domains):
        return Domain("UNKNOWN", None)
    least = min(d.bp for d in domains)
    return Domain("FULL" if least == MAX_BP else "BOUND", least)


def scope(bp, joint):
    if bp is None:
        return "NO_CASH_ENDPOINT"
    if joint.status == "UNKNOWN":
        return "JOINT_UNKNOWN"
    if joint.bp is None or bp > joint.bp:
        return "DIAGNOSTIC_AFTER_STOP"
    return "RECORDED_CONDITIONAL"


def cash_row(result, book, common):
    packet, prior = result.packet, result.prior
    limit, continuous = result.limit, result.continuous
    return dict(
        year=packet.year, model=packet.model, month=packet.month, signal=packet.signal,
        last_bp=limit.bp, continuous_bp=continuous.bp, status=limit.status,
        slack_at_bp_micro=limit.slack, slack_right_micro=limit.right_slack,
        continuous_status=continuous.status, continuous_slack_at_bp_micro=continuous.slack,
        jump_micro=limit.jump,
        jumping_price_count=None if limit.right_slack is None else sum(
            bp_integral(price, limit.bp) for price, _ in prior.by_price
        ),
        cash_micro=packet.cash, day_cash_micro=packet.day_cash, reserve_micro=packet.reserve,
        slack_at_0_micro=packet.surplus, verified_prior=prior.confirmed,
        input_prior_status=packet.prior_status,
        prior_slope_micro_per_bp=prior.slope if prior.confirmed else None,
        right_reason={"FULL": "OUTSIDE_0_200", "EMPTY": "FAIL_AT_ZERO",
                      "UNKNOWN": "PRIOR_SETTLEMENT_UNKNOWN"}.get(limit.status),
        joint_book_last_bp=book.joint.bp, joint_year_last_bp=common.bp,
        discrete_scope_book=scope(limit.bp, book.joint),
        discrete_scope_year=scope(limit.bp, common),
        unknown_buy_orders=len(packet.unknown_buys),
        omitted_reserve_micro=packet.omitted_reserve,
        last_bp_without_unknown_buys=result.omitted_limit.bp,
        status_without_unknown_buys=result.omitted_limit.status,
        continuous_bp_without_unknown_buys=result.omitted_continuous.bp,
        continuous_status_without_unknown_buys=result.omitted_continuous.status,
        discrete_boundary_changed=result.changed, continuous_boundary_changed=result.changed_continuous,
    )


def bp_integral(price, bp):
    return (price * bp / BP_SCALE).denominator == 1


def limiting_signals(results, field, domain):
    if domain.status == "FULL":
        return ()
    return tuple(
        r.packet.signal for r in results if domain_key(getattr(r, field)) == domain_key(domain)
    )


def book_row(book, results, common):
    d = intersection([r.limit for r in results])
    c = intersection([r.continuous for r in results])
    od = intersection([r.omitted_limit for r in results])
    oc = intersection([r.omitted_continuous for r in results])
    if book.joint.bp is not None and d.bp is not None:
        require(book.joint.bp <= d.bp, f"Общая граница выше кассовой {book.year}/{book.model}")
    return dict(
        year=book.year, model=book.model, last_bp=d.bp, status=d.status,
        limiting_signals="|".join(limiting_signals(results, "limit", d)),
        continuous_bp=c.bp, continuous_status=c.status,
        continuous_limiting_signals="|".join(limiting_signals(results, "continuous", c)),
        joint_last_bp=book.joint.bp, joint_status=book.joint.status,
        joint_year_last_bp=common.bp, joint_year_status=common.status,
        cash_endpoint_scope=scope(d.bp, book.joint),
        last_bp_without_unknown_buys=od.bp, status_without_unknown_buys=od.status,
        continuous_bp_without_unknown_buys=oc.bp, continuous_status_without_unknown_buys=oc.status,
        limiting_signals_without_unknown_buys="|".join(limiting_signals(results, "omitted_limit", od)),
        continuous_limiting_signals_without_unknown_buys="|".join(
            limiting_signals(results, "omitted_continuous", oc)
        ),
    )


@dataclass(frozen=True)
class Buffer:
    amount: int | Fraction | None
    lower_bound: int | Fraction
    witnesses: tuple[str, ...]


def take_buffer(values):
    """Максимальный дефицит. Все связанные сигналы сохраняются в порядке календаря"""
    known = [(signal, slack) for signal, slack in values if slack is not None]
    min_slack = min((value for _, value in known), default=None)
    bound = max(0, -min_slack) if min_slack is not None else 0
    complete = len(known) == len(values)
    witnesses = tuple(signal for signal, value in known if value == min_slack) if complete else ()
    return Buffer(bound if complete else None, bound, witnesses)


def cash_stage(signal, stop):
    if not signal:
        return None
    if stop is None or signal < stop:
        return "BEFORE_FIRST_STOP"
    return "AT_FIRST_STOP" if signal == stop else "AFTER_FIRST_STOP"


def buffer_row(book, results, bp, book_stop, year_stop):
    discrete, continuous, omitted, omitted_continuous = [], [], [], []
    cash_fail, cash_unknown = [], []
    for result in results:
        packet, prior = result.packet, result.prior
        signal, surplus, removed = packet.signal, packet.surplus, packet.omitted_reserve
        expense = prior.expense(bp) if prior.confirmed else None
        exact = prior.slope_expense(bp) if prior.confirmed else None
        discrete.append((signal, surplus - expense if expense is not None else None))
        continuous.append((signal, surplus - exact if exact is not None else None))
        omitted.append((signal, surplus + removed - expense if expense is not None else None))
        omitted_continuous.append((signal, surplus + removed - exact if exact is not None else None))
        status = cash_status(surplus, expense)
        if status == "FAIL":
            cash_fail.append(signal)
        elif status == "UNKNOWN":
            cash_unknown.append(signal)
    d, c, od, oc = map(take_buffer, (discrete, continuous, omitted, omitted_continuous))
    first = cash_fail[0] if cash_fail else None
    binding = d.witnesses[0] if d.witnesses else None
    book_date, book_reasons = book_stop
    year_date, year_reasons = year_stop
    rounding = d.amount - c.amount if d.amount is not None and c.amount is not None else None
    if rounding is not None:
        require(rounding >= 0, f"Округление уменьшило запас {book.year}/{book.model}/{bp}")
    return dict(
        year=book.year, model=book.model, bp=bp, buffer_micro=d.amount,
        continuous_buffer_micro=c.amount, first_fail_signal=first, binding_signal=binding,
        buffer_usd=usd(d.amount), buffer_bp_of_start=start_bp(d.amount),
        continuous_buffer_usd=usd(c.amount), continuous_buffer_bp_of_start=start_bp(c.amount),
        rounding_buffer_micro=rounding, rounding_buffer_usd=usd(rounding),
        rounding_buffer_bp_of_start=start_bp(rounding),
        rounding_share_of_discrete=Fraction(rounding, d.amount) if d.amount else None,
        status="FAIL" if cash_fail else "UNKNOWN" if cash_unknown else "PASS",
        amount_status="UNKNOWN" if d.amount is None else "EXACT",
        known_shortfall_lower_bound_micro=d.lower_bound,
        binding_signals="|".join(d.witnesses), continuous_binding_signals="|".join(c.witnesses),
        first_cash_unknown_signal=cash_unknown[0] if cash_unknown else None,
        first_joint_stop_date=book_date, first_joint_stop_reasons=book_reasons,
        first_year_stop_date=year_date, first_year_stop_reasons=year_reasons,
        scope_book="DIAGNOSTIC_AT_OR_AFTER_STOP" if book_date else "RECORDED_CONDITIONAL",
        scope_year="DIAGNOSTIC_AT_OR_AFTER_STOP" if year_date else "RECORDED_CONDITIONAL",
        first_fail_stage_book=cash_stage(first, book_date),
        first_fail_stage_year=cash_stage(first, year_date),
        binding_stage_book=cash_stage(binding, book_date),
        binding_stage_year=cash_stage(binding, year_date),
        buffer_without_unknown_buys_micro=od.amount,
        continuous_buffer_without_unknown_buys_micro=oc.amount,
        omission_understates_buffer_micro=d.amount - od.amount
        if d.amount is not None and od.amount is not None else None,
    )


def usd(micro):
    return Fraction(micro, MICRO_PER_USD) if micro is not None else None


def start_bp(micro):
    return Fraction(micro * BP_SCALE, START_MICRO) if micro is not None else None


def year_obstacle(books, bp):
    candidates = [(book.model, *obstacle(book, bp)) for book in books]
    first = min((day for _, day, _ in candidates if day), default=None)
    return first, "|".join(
        f"{model}:{reason}:{month}"
        for model, day, reasons in candidates if day == first
        for reason, month in reasons
    )


def analyze(books: list[Book]):
    cash, buffers, annual, omission = [], [], [], []
    for year in sorted({book.year for book in books}):
        same_year = [book for book in books if book.year == year]
        common = intersection([book.joint for book in same_year])
        year_stops = {bp: year_obstacle(same_year, bp) for bp in CONTROL_BP}
        for book in same_year:
            results = analyze_book(book)
            check_controls(book, results)
            annual.append(book_row(book, results, common))
            for result in results:
                row = cash_row(result, book, common)
                cash.append(row)
                for order in result.packet.unknown_buys:
                    omission.append(dict(
                        year=book.year, model=book.model, month=result.packet.month,
                        signal=result.packet.signal, security_id=order.security_id,
                        submitted=order.qty, limit_cents=order.limit_cents,
                        execution_status="UNKNOWN", line_reserve_micro=order.reservation,
                        packet_omitted_reserve_micro=result.packet.omitted_reserve,
                        discrete_boundary_changed=result.changed,
                        continuous_boundary_changed=result.changed_continuous,
                    ))
            for bp in CONTROL_BP:
                day, reasons = obstacle(book, bp)
                book_stop = day, "|".join(f"{reason}:{month}" for reason, month in reasons)
                buffers.append(buffer_row(book, results, bp, book_stop, year_stops[bp]))
    return cash, buffers, annual, omission
