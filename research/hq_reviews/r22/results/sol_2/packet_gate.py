"""Проверка описи, резерва подачи и стоимости условных исполнений R22."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from research.hq_reviews.r20.results.sol_2 import run as ledger
from research.hq_reviews.r22 import packets


MANIFEST, ORDERS, FILLS, COSTS = "packets.csv", "orders.csv", "fills.csv", "expected_cost.csv"
SIGNAL_MARKS, CLOSES = "marks.csv", "closes.csv"
CONFIRMED_CLOSE = "conditional_nominal_vendor_close"
COMMISSION = Fraction(3, 10_000)


@dataclass(frozen=True)
class Packet:
    key: tuple[str, str, str]
    manifest: dict
    orders: tuple[dict, ...]
    reserved: Fraction
    settled: Fraction


@dataclass(frozen=True)
class Execution:
    trades: tuple
    buy_spent: Fraction
    sale_pending: Fraction
    settled: Fraction


def _indexed(rows, fields, source, packet_key):
    overall = dict(zip(packets.PACKAGE, packet_key))
    try:
        return packets.unique(rows, fields)
    except KeyError as exc:
        raise ledger.Rejected("UNKNOWN", source, {**overall, "field": exc.args[0]},
                              "missing_key_field") from exc
    except ValueError as exc:
        issue = exc.args[0]
        if isinstance(issue, tuple) and issue[0] == "duplicate":
            raise ledger.Rejected("STOP", source, dict(zip(fields, issue[1])), "duplicate_key") from exc
        if isinstance(issue, tuple) and issue[0] == "empty or invalid field":
            raw = issue[2]
            state = "UNKNOWN" if any(value in ("", "UNKNOWN", None) for value in raw) else "STOP"
            raise ledger.Rejected(state, source, {**overall, **dict(zip(fields, raw))},
                                  "invalid_key") from exc
        raise ledger.Rejected("STOP", source, overall, "invalid_key") from exc


def _verify(packet_key, manifest, orders, outputs=None):
    """Опись поступает от отправителя, пересоздание в verify служит только сверке."""
    outputs = {} if outputs is None else outputs
    try:
        packets.verify((manifest,), orders, **outputs)
    except ValueError as exc:
        issue = exc.args[0]
        context = dict(zip(packets.PACKAGE, packet_key))
        if isinstance(issue, tuple):
            name, *terms = issue
            if name in outputs and terms[0] == "missing or extra":
                expected = {tuple(row[field] for field in packets.TRADE) for row in orders}
                for source, rows in outputs.items():
                    observed = {tuple(row[field] for field in packets.TRADE) for row in rows}
                    extra = observed - expected
                    if extra:
                        raise ledger.Rejected("STOP", source, dict(zip(packets.TRADE, min(extra))),
                                              "unexpected_dependent_key") from exc
                raise ledger.Rejected("UNKNOWN", name, dict(zip(packets.TRADE, terms[1])),
                                      "missing_dependent_key") from exc
            if name == "order commitment":
                raise ledger.Rejected("STOP", MANIFEST, context, "order_commitment_mismatch") from exc
            if name in ("unexpected order", "zero submission"):
                reason = "unexpected_order_key" if name == "unexpected order" else "zero_submission"
                raise ledger.Rejected("STOP", ORDERS, dict(zip(packets.TRADE, terms[0])), reason) from exc
            if name == "empty or invalid field":
                fields, raw = terms
                state = "UNKNOWN" if any(value in ("", "UNKNOWN", None) for value in raw) else "STOP"
                raise ledger.Rejected(state, ORDERS, dict(zip(fields, raw)), "invalid_order_field") from exc
        raise ledger.Rejected("STOP", ORDERS, context, "invalid_packet_submission") from exc


def certify(key, manifests, orders, held, signal_quotes, settled):
    """Резерв только по известным на сигнале подачам и расчетным деньгам."""
    context = dict(zip(packets.PACKAGE, key))
    declared = _indexed(manifests, packets.PACKAGE, MANIFEST, key)
    unexpected = declared.keys() - {key}
    if unexpected:
        raise ledger.Rejected("STOP", MANIFEST, dict(zip(packets.PACKAGE, min(unexpected))),
                              "unexpected_packet")
    ledger.require(key in declared, MANIFEST, context, "missing_packet", "UNKNOWN")
    manifest = dict(declared[key])
    source = _indexed(orders, packets.TRADE, ORDERS, key)
    rows = tuple(dict(source[k]) for k in sorted(source))
    _verify(key, manifest, rows)

    reserved = Fraction(0)
    for row in rows:
        trade_key = {field: row[field] for field in packets.TRADE}
        sid = row["security_id"]
        before = ledger.exact(row["held_at_signal"], ORDERS, trade_key, "held_at_signal")
        shares = ledger.exact(row["signed_order"], ORDERS, trade_key, "signed_order")
        ledger.require(before.denominator == shares.denominator == 1, ORDERS, trade_key,
                       "nonintegral_order_or_holding")
        current = held.get(sid, 0)
        ledger.require(before == current, ORDERS, trade_key, "held_at_signal_mismatch")
        ledger.require(shares >= -current, ORDERS, trade_key, "sale_exceeds_held_shares")
        ledger.require(sid in signal_quotes, SIGNAL_MARKS, trade_key, "missing_signal_mark", "UNKNOWN")
        active, price = signal_quotes[sid]
        buying = shares > 0
        ledger.require(not buying or active, ORDERS, trade_key, "purchase_inactive_security")
        ledger.require(price is not None, SIGNAL_MARKS, trade_key, "missing_signal_mark", "UNKNOWN")
        cprice = ledger.exact(row["signal_mark_usd"], ORDERS, trade_key, "signal_mark_usd")
        limit = ledger.exact(row["order_limit_usd"], ORDERS, trade_key, "order_limit_usd")
        ledger.require(cprice == price and price > 0, ORDERS, trade_key, "signal_mark_mismatch")
        ideal_limit = Fraction(floor(105 * price) if buying else ceil(95 * price), 100)
        ledger.require(limit == ideal_limit, ORDERS, trade_key, "order_limit_mismatch")
        if buying:
            reserved += shares * limit * (1 + COMMISSION)

    ledger.require(reserved <= settled, ORDERS,
                   {**context, "reserve_usd": ledger.amount_text(reserved),
                    "settled_usd": ledger.amount_text(settled)}, "insufficient_cash_at_signal")
    return Packet(key, manifest, rows, reserved, settled)


def execution(packet, fills, costs, closes, settled, held):
    """Проверить условный исход и отдельно расход до сделок этой сессии."""
    indexed_fills = _indexed(fills, packets.TRADE, FILLS, packet.key)
    indexed_costs = _indexed(costs, packets.TRADE, COSTS, packet.key)
    _verify(packet.key, packet.manifest, packet.orders,
            {FILLS: indexed_fills.values(), COSTS: indexed_costs.values()})

    trades = []
    buy_spent = sale_pending = Fraction(0)
    for order in packet.orders:
        key = tuple(order[field] for field in packets.TRADE)
        detail = dict(zip(packets.TRADE, key))
        sid = key[-1]
        filled = indexed_fills[key]
        raw_fee = indexed_costs[key]["commission_usd"]
        raw_shares, raw_price = filled["archived_fill"], filled["fill_price_usd"]
        shares = ledger.exact(raw_shares, FILLS, detail, "archived_fill")
        fee = ledger.exact(raw_fee, COSTS, detail, "commission_usd")
        ledger.require(shares.denominator == 1, FILLS, detail, "nonintegral_fill")
        ledger.require(fee >= 0, COSTS, detail, "negative_commission")
        ledger.require(sid in closes, CLOSES, detail, "missing_dated_close", "UNKNOWN")
        quote, status = closes[sid]
        ledger.require(status == CONFIRMED_CLOSE, CLOSES, detail, "unconfirmed_dated_close", "UNKNOWN")
        close = ledger.exact(quote, CLOSES, detail, "close_usd")
        ledger.require(close > 0, CLOSES, detail, "nonpositive_close")
        requested = ledger.exact(order["signed_order"], ORDERS, detail, "signed_order")
        limit = ledger.exact(order["order_limit_usd"], ORDERS, detail, "order_limit_usd")
        inside = close <= limit if requested > 0 else close >= limit
        ledger.require(shares == (requested if inside else 0), FILLS, detail, "conditional_fill_mismatch")
        if inside:
            price = ledger.exact(raw_price, FILLS, detail, "fill_price_usd")
            ledger.require(price == close, FILLS, detail, "fill_price_differs_from_dated_close")
            ledger.require(shares >= -held.get(sid, 0), FILLS, detail, "sale_exceeds_held_shares")
        else:
            ledger.require(raw_price == "", FILLS, detail, "refusal_has_price")
        gross = abs(shares) * close
        ledger.require(fee == gross * COMMISSION, COSTS, detail, "commission_mismatch")
        if shares > 0:
            buy_spent += gross + fee
        elif shares < 0:
            sale_pending += gross - fee
        trades.append((detail, raw_shares, raw_price, raw_fee))

    detail = dict(zip(packets.PACKAGE, packet.key))
    ledger.require(buy_spent <= settled, FILLS,
                   {**detail, "buy_spent_usd": ledger.amount_text(buy_spent),
                    "settled_usd": ledger.amount_text(settled)}, "insufficient_cash_before_execution")
    return Execution(tuple(trades), buy_spent, sale_pending, settled)
