"""Проверка количества и кассы по уже записанным операциям."""
from dataclasses import dataclass
from decimal import Decimal
from collections import defaultdict

from inputs_a27 import D, END, ORIGIN, ZERO, need


@dataclass(frozen=True)
class Claim:
    sid: str
    ex: str
    payable: str
    units: Decimal
    rate: Decimal
    source: str

    @property
    def amount(self):
        return self.units * self.rate


@dataclass(frozen=True)
class PendingSale:
    sid: str
    trade: str
    release: str
    net: Decimal


@dataclass(frozen=True)
class AccountDay:
    holdings: dict
    unknown_positions: frozenset
    settled: Decimal | None
    unsettled: Decimal | None
    rights: Decimal | None
    claim_count: int | None
    fees: Decimal
    buys: Decimal
    sales: Decimal
    accrued: Decimal | None
    paid: Decimal | None
    released: Decimal | None
    ratios: dict
    reasons: tuple


def row(model, day, sid, kind, value, *, units=None, rate=None, origin=None, due=None, source):
    return {"model": model, "date": day, "security_id": sid, "type": kind, "amount_usd": value,
            "units_before_ex": units, "per_share_usd": rate, "origin": origin, "scheduled_date": due,
            "source": source}


def audit_account(book, dates, clearing, events):
    held, snapshots = {}, {}
    claims, sales = [], []
    cash, rights_unknown, sales_unknown = D(100000), False, False
    unknown_positions, reasons = set(), []
    movements = []
    by_day = defaultdict(dict)
    for (date, sid), event in events.items():
        by_day[date][sid] = event
    for day in dates:
        new_claim, paid, release, fees, gross_buys, net_sales = (ZERO,) * 6
        recorded = book.fills.get(day, ())
        traded = {f.sid for f in recorded}
        ratios = {}
        # Освобождение прежних расчетов происходит до торгов
        released = [s for s in sales if s.release == day]
        sales = [s for s in sales if s.release != day]
        for s in released:
            release += s.net
            movements.append(row(book.name, day, s.sid, "sale_settlement", s.net, origin=s.trade,
                                 due=s.release, source="trade_dates"))
        cash += release
        claim_gap_today = False
        for sid, event in sorted(by_day.get(day, {}).items()):
            before = held.get(sid, ZERO)
            if not before and sid not in unknown_positions:
                continue
            kind, ratio = event["kind"], event["ratio"]
            cash_only_gap = kind == "UNKNOWN" and event["reason"] in {
                "unconfirmed_cash_amount_or_pay_date", "unconfirmed_cash_terms"
            }
            if kind == "dividends" and sid not in unknown_positions:
                rate, payable = event["amount"], event["pay"]
                if rate == 0 and ratio == 1:
                    continue
                if rate is not None and rate > 0 and payable >= day and ratio == 1:
                    claim = Claim(sid, day, payable, before, rate, event["source"])
                    claims.append(claim)
                    new_claim += claim.amount
                    movements.append(row(book.name, day, sid, "dividend_entitlement", claim.amount,
                                         units=before, rate=rate, origin=day, due=payable, source=claim.source))
                    continue
                cash_only_gap = True
            if kind == "splits" and ratio is not None and ratio > 0 and ratio != 1 and sid not in traded:
                new = before * ratio
                if new == new.to_integral_value() and sid not in unknown_positions:
                    held[sid] = new
                    ratios[sid] = ratio
                    movements.append(row(book.name, day, sid, "share_basis", None, units=before,
                                         rate=None, origin=day, due=None, source=event["source"]))
                    continue
            claim_gap_today = True
            rights_unknown = True
            if not cash_only_gap and kind != "dividends":
                unknown_positions.add(sid)
            why = event["reason"] or "unconfirmed_archived_event_or_units"
            reasons.append(f"{day}/{sid}/{why}")
        for fill in recorded:
            fees += fill.fee
            after = held.get(fill.sid, ZERO) + fill.qty
            if after < 0:
                unknown_positions.add(fill.sid)
                reasons.append(f"{day}/{fill.sid}/archived_sale_exceeds_confirmed_units")
            held[fill.sid] = after
            if fill.qty > 0:
                gross_buys += fill.qty * fill.price + fill.fee
            else:
                net = -fill.qty * fill.price - fill.fee
                net_sales += net
                term = clearing.get(day, {})
                due = term.get("candidate_first_open_with_proceeds")
                if not due or due <= day or due <= END and due not in book.daily:
                    sales_unknown = True
                    reasons.append(f"{day}/{fill.sid}/unconfirmed_sale_settlement_date")
                else:
                    sales.append(PendingSale(fill.sid, day, due, net))
        if not (sales_unknown or rights_unknown):
            need(cash >= gross_buys, f"{book.name} {day}: архивные покупки превышают доступную кассу до выплат")
        cash -= gross_buys
        # В модельных книгах выплаты зачисляются после сделок первой подходящей сессии
        paying = [c for c in claims if c.payable <= day]
        claims = [c for c in claims if c.payable > day]
        for c in paying:
            paid += c.amount
            movements.append(row(book.name, day, c.sid, "dividend_payment", c.amount, units=c.units,
                                 rate=c.rate, origin=c.ex, due=c.payable, source=c.source))
        cash += paid
        snapshots[day] = AccountDay(
            {sid: q for sid, q in held.items() if q and sid not in unknown_positions},
            frozenset(unknown_positions),
            None if rights_unknown or sales_unknown else cash,
            None if sales_unknown else sum((s.net for s in sales), ZERO),
            None if rights_unknown else sum((c.amount for c in claims), ZERO),
            None if rights_unknown else len(claims),
            fees, gross_buys, net_sales, None if claim_gap_today else new_claim,
            None if rights_unknown else paid, None if sales_unknown else release,
            ratios, tuple(reasons),
        )
    need(dates[0] == ORIGIN and dates[-1] == END, "Границы восстановления состояния")
    return snapshots, movements
