"""Подписанные номиналы и ценовой результат на сохраненных количествах"""

from source import CENT_MICRO, END, FEES, MODELS, PACKETS, SCOPE, START_NAV, InputStop

SIDES = ("BUY", "SELL")
LEDGER_COLUMNS = (
    "signal_notional_micro", "close_notional_micro", "movement_micro", "turnover_micro", "fee_micro",
)


def trade_amounts(trade, fee):
    qty, close = trade["signed_qty"], trade["price_cents"]
    signal_nominal = CENT_MICRO * qty * trade["mark_cents"]
    close_nominal = CENT_MICRO * qty * close
    return {
        "signal_notional_micro": signal_nominal, "close_notional_micro": close_nominal,
        "movement_micro": close_nominal - signal_nominal,
        "turnover_micro": CENT_MICRO * abs(qty) * close, "fee_micro": fee * abs(qty) * close,
    }


def holding_price(case, model, start, end):
    return CENT_MICRO * sum(
        qty * (case.marks[end, issue] - case.marks[start, issue])
        for issue, qty in case.positions[model, start].items()
    )


def sum_amounts(rows):
    return {col: sum(row[col] for row in rows) for col in LEDGER_COLUMNS}


def timing_tables(case):
    first, second = PACKETS.values()
    price_intervals = {
        model: (holding_price(case, model, first, second), holding_price(case, model, second, END))
        for model in MODELS
    }
    aggregate, dates, lines, holds = [], [], [], []
    for model in MODELS:
        model_trades = [row for row in case.trades if row["model"] == model]
        terminal = case.equity(model, END)
        for fee in FEES:
            context = {
                "scope": SCOPE, "model": model, "fee_bp": fee, "mode": "MARK",
                "status": case.statuses[model, fee],
            }
            ledger = []
            for trade in model_trades:
                qty = trade["signed_qty"]
                sign = 1 if qty > 0 else -1
                amounts = trade_amounts(trade, fee)
                ledger.append({
                    **context, "signal": trade["signal"], "execution": trade["execution"],
                    "security_id": trade["security_id"], "symbol": trade["symbol"],
                    "side": "BUY" if qty > 0 else "SELL", "signed_qty": qty,
                    "mark_cents": trade["mark_cents"], "close_cents": trade["price_cents"],
                    "limit_cents": trade["limit_cents"],
                    "limit_slack_cents": sign * (trade["limit_cents"] - trade["price_cents"]),
                    **amounts, "timing_price_micro": -amounts["movement_micro"],
                })
            lines.extend(ledger)

            for signal, execution in PACKETS.items():
                for side in SIDES:
                    selected = [row for row in ledger if row["execution"] == execution and row["side"] == side]
                    amounts = sum_amounts(selected)
                    dates.append({
                        **context, "signal": signal, "execution": execution, "side": side,
                        "orders": len(selected), **amounts, "timing_price_micro": -amounts["movement_micro"],
                    })

            amounts = sum_amounts(ledger)
            reference = terminal - amounts["signal_notional_micro"]
            price = reference - amounts["movement_micro"]
            end = START_NAV + price + case.grants[model] - amounts["fee_micro"]
            if sum(price_intervals[model]) != price or end != case.end_nav[model, fee]:
                raise InputStop(f"Разложение не сходится с оценками: {model}, {fee}")
            aggregate.append({
                **context, "reference_micro": reference, "movement_micro": amounts["movement_micro"],
                "price_micro": price, "timing_price_micro": -amounts["movement_micro"],
                "terminal_equity_micro": terminal, "signal_notional_micro": amounts["signal_notional_micro"],
                "close_notional_micro": amounts["close_notional_micro"], "grants_micro": case.grants[model],
                "fees_micro": amounts["fee_micro"], "end_micro": end,
            })
            for (start, end_date), effect in zip(((first, second), (second, END)), price_intervals[model], strict=True):
                holds.append({**context, "start": start, "end": end_date, "price_micro": effect})
    return {
        "timing.csv": aggregate, "timing_by_date_side.csv": dates,
        "timing_by_trade.csv": lines, "holding_price.csv": holds,
    }
