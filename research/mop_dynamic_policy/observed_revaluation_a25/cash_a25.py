"""Права, выплаты и расчеты по сохраненным исполнениям без повторной торговли."""
from bisect import bisect_left
from dataclasses import dataclass
from decimal import Decimal

from inputs_a25 import D, LAST_EXECUTION, ORIGIN, money, need, whole


ZERO = D(0)


@dataclass(frozen=True)
class Claim:
    ex: str
    sid: str
    units: Decimal
    rate: Decimal
    value: Decimal
    payable: str
    posted: str | None
    source: str


@dataclass(frozen=True)
class Sale:
    trade: str
    sid: str
    net: Decimal
    release: str


@dataclass(frozen=True)
class LedgerEvidence:
    positions: dict
    claims: tuple[Claim, ...]
    sales: tuple[Sale, ...]
    stops: tuple[tuple[str, str, str], ...]


def first_session(sessions, date):
    k = bisect_left(sessions, date)
    return sessions[k] if k < len(sessions) else None


def ledger_evidence(book, events, sessions, clearing, snapshot_days):
    """Выгрузить права из прежних лотов и календаря, сохранив только требуемые снимки."""
    time = sorted(sessions)
    daily_fills, daily_events = {}, {}
    for date, sid, qty, price, fee in book["fills"]:
        need(ORIGIN < date <= LAST_EXECUTION and date in sessions, "Исполнение вне архива A25")
        daily_fills.setdefault(date, []).append((sid, whole(qty), money(price), money(fee)))
    for (date, sid), event in events.items():
        need(ORIGIN < date <= LAST_EXECUTION and date in sessions, "Событие вне архива A25")
        daily_events.setdefault(date, []).append((sid, event))
    held, snapshots = {}, {}
    claims, sales, stops = [], [], []
    for day in time:
        fills = daily_fills.get(day, [])
        traded = {x[0] for x in fills}
        for sid, event in sorted(daily_events.get(day, [])):
            units = held.get(sid, ZERO)
            if not units:
                continue
            if event["kind"] == "dividends":
                amount, pay = event["amount"], event["pay"]
                if amount is None or amount <= 0 or pay < day or event["ratio"] != 1:
                    stops.append((day, sid, "unconfirmed_dividend_terms"))
                    continue
                claims.append(Claim(day, sid, units, amount, units * amount, pay,
                                    first_session(time, pay), event["source"]))
            elif event["kind"] == "splits":
                ratio = event["ratio"]
                if ratio is None or ratio <= 0 or ratio == 1 or sid in traded:
                    stops.append((day, sid, "unconfirmed_split_or_fill_basis"))
                    continue
                adjusted = units * ratio
                if adjusted != adjusted.to_integral_value():
                    stops.append((day, sid, "unconfirmed_fractional_delivery"))
                    continue
                held[sid] = adjusted
            else:
                stops.append((day, sid, event["reason"] or "unconfirmed_event"))
        for sid, qty, price, fee in fills:
            held[sid] = held.get(sid, ZERO) + qty
            if held[sid] < 0:
                stops.append((day, sid, "unconfirmed_archived_quantity_basis"))
            if qty < 0:
                term = clearing.get(day)
                due = None if term is None else term["candidate_first_open_with_proceeds"]
                if not due or due <= day or due <= LAST_EXECUTION and due not in sessions:
                    stops.append((day, sid, "unconfirmed_settlement_session"))
                else:
                    sales.append(Sale(day, sid, -qty * price - fee, due))
        if day in snapshot_days:
            snapshots[day] = {sid: value for sid, value in held.items() if value}
    return LedgerEvidence(snapshots, tuple(claims), tuple(sales), tuple(stops))


def event_record(packet, kind, day, sid, *, value, units=None, rate=None, origin=None, due=None, source):
    return {
        "model": packet.model, "signal": packet.signal, "execution": packet.execution,
        "type": kind, "effective_date": day, "security_id": sid, "units_before_ex": units,
        "usd_per_share": rate, "amount_usd": value, "original_date": origin,
        "payable_or_release": due, "source": source,
    }


def cash_bridge(packet, evidence, buy_cost, sale_net):
    """Сверить права и обе кассы только между сигналом и первой оценкой."""
    signal, execution = packet.signal, packet.execution
    prior_stops = [(day, sid, why) for day, sid, why in evidence.stops if day <= execution]
    if prior_stops:
        return None, [], "|".join(f"{day}/{sid}/{why}" for day, sid, why in prior_stops)
    held = {t.sid: t.held for t in packet.trades if t.held}
    if evidence.positions.get(signal) != held:
        return None, [], "initial_position_mismatch"
    positions = evidence.positions.get(execution)
    if positions is None:
        return None, [], "missing_archived_position_witness"
    starting_rights = tuple(c for c in evidence.claims
                            if c.ex <= signal and (c.posted is None or c.posted > signal))
    starting_sales = tuple(s for s in evidence.sales if s.trade <= signal < s.release)
    closing_rights = tuple(c for c in evidence.claims
                           if c.ex <= execution and (c.posted is None or c.posted > execution))
    closing_sales = tuple(s for s in evidence.sales if s.trade <= execution < s.release)
    pending_rights = sum((c.value for c in starting_rights), ZERO)
    pending_sales = sum((s.net for s in starting_sales), ZERO)
    if (pending_rights, pending_sales) != (packet.receivables, packet.unsettled):
        return None, [], (f"opening_claims_delta={pending_rights - packet.receivables},"
                          f"opening_sales_delta={pending_sales - packet.unsettled}")
    accrued = tuple(c for c in evidence.claims if signal < c.ex <= execution)
    paid = tuple(c for c in evidence.claims if c.posted and signal < c.posted <= execution)
    settled = tuple(s for s in evidence.sales if signal < s.release <= execution)
    inc_rights = sum((c.value for c in accrued), ZERO)
    paid_total = sum((c.value for c in paid), ZERO)
    released = sum((s.net for s in settled), ZERO)
    if packet.settled + released < buy_cost:
        return None, [], "archived_buy_outlay_exceeds_pretrade_cash"
    close_cash = packet.settled - buy_cost + released + paid_total
    close_pending = packet.unsettled + sale_net - released
    close_rights = packet.receivables + inc_rights - paid_total
    if (close_pending, close_rights) != (sum((s.net for s in closing_sales), ZERO),
                                        sum((c.value for c in closing_rights), ZERO)):
        return None, [], "closing_requirements_mismatch"
    rows = [event_record(packet, "dividend_entitlement", c.ex, c.sid, value=c.value, units=c.units,
                         rate=c.rate, origin=c.ex, due=c.payable, source=c.source) for c in accrued]
    rows.extend(event_record(packet, "dividend_payment", c.posted, c.sid, value=c.value, units=c.units,
                             rate=c.rate, origin=c.ex, due=c.payable, source=c.source) for c in paid)
    rows.extend(event_record(packet, "sale_settlement", s.release, s.sid, value=s.net,
                             origin=s.trade, due=s.release, source="trade_dates") for s in settled)
    return {
        "positions": positions, "settled": close_cash, "unsettled": close_pending,
        "rights": close_rights, "open_claim_count": len(closing_rights), "starting_claim_count": len(starting_rights),
        "new_claim": inc_rights, "dividend_paid": paid_total, "released_sale_cash": released,
    }, rows, ""
