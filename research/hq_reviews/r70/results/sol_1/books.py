"""Статическая сверка архивных партий и текущих строк R68"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F


YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
CLASSES: tuple[str, ...] = ("entry", "increase", "reduce", "exit", "unknown")
ARCHIVE = "ARCHIVE"
CURRENT = "R68"
COMMON_END = "2020-12-30"
FEE_RATE = F(3, 10_000)
ARCHIVE_CASH = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")
CURRENT_CASH = ("cash_micro", "pending_micro", "rights_micro")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


def amount(row, field, key) -> F:
    value = row.get(field)
    if value in ("", "UNKNOWN", "ABSENT", None, "STOP"):
        raise Issue("STOP" if value == "STOP" else "UNKNOWN", f"{key}/{field}", "нет значения")
    try:
        return F(value)
    except (ValueError, TypeError, ZeroDivisionError):
        raise Issue("STOP", f"{key}/{field}", "ожидается точное число") from None


def integer(row, field, key, signed=False) -> int:
    value = amount(row, field, key)
    require(value.denominator == 1 and (signed or value >= 0), f"{key}/{field}", "неверное количество")
    return value.numerator


def group(rows, *keys):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[field] for field in keys)].append(row)
    return result


def unique(rows, column, label):
    result = {}
    for row in rows:
        key = row.get(column)
        require(key and key not in result, label, f"пустой или повторный ключ {key}")
        result[key] = row
    return result


@dataclass(frozen=True)
class Batch:
    signal: str
    execution: str
    buy: F
    sell: F
    fees: F
    nav_close: F
    proven_pre_nav: F | None
    proof: str
    classes: dict[str, F]
    checks: dict

    @property
    def gross(self) -> F:
        return self.buy + self.sell

    @property
    def conditional_pre_nav(self) -> F:
        return self.nav_close + self.fees


@dataclass(frozen=True)
class Book:
    version: str
    year: str
    model: str
    days: dict[str, F]
    batches: tuple[Batch, ...]
    source_status: str
    reported_turnover: F | None = None


def side(shares: int | None):
    return None if shares is None else "BUY" if shares > 0 else "SELL"


def compare_orders(local, submitted, key):
    def order(row):
        if row is None:
            return None, None
        qty = integer(row, "field_2", key, signed=True)
        limit = amount(row, "field_3", key)
        require(qty != 0 and limit > 0, key, "неверная сторона или лимит")
        return qty, limit

    lq, lp = order(local)
    sq, sp = order(submitted)
    if lq is None or sq is None:
        status = "SUBMITTED_ONLY" if lq is None else "LOCAL_ONLY"
    elif side(lq) != side(sq):
        status = "SIDE_CHANGED"
    elif lq != sq:
        status = "QUANTITY_CHANGED"
    elif lp != sp:
        status = "LIMIT_CHANGED"
    else:
        status = "MATCH"
    return lq, lp, sq, sp, status


def positions_after(before, fills, count_before, count_after, next_holdings=None):
    after = before.copy()
    for sid, qty in fills.items():
        after[sid] = after.get(sid, 0) + qty
    count = sum(qty > 0 for qty in after.values())
    counts_match = len(before) == count_before and count == count_after and all(qty >= 0 for qty in after.values())
    affected = set()
    if next_holdings is not None:
        affected = {sid for sid in after.keys() | next_holdings.keys()
                    if after.get(sid, 0) != next_holdings.get(sid, 0)}
    return counts_match, count, affected


def trade_class(held, change, proved=True):
    if not proved or held + change < 0:
        return "unknown"
    if change > 0:
        return "entry" if held == 0 else "increase"
    return "exit" if held + change == 0 else "reduce"


def archive_package(year, model, signal, execution, daily, prior, next_holdings, next_complete, locals_, submitted, fills, packet):
    key = f"{year}/{model}/{signal}"
    require(len(submitted) == integer(packet, "lines", key), key, "подачи не восстанавливают размер пакета", "UNKNOWN")
    require(fills.keys() <= submitted.keys(), key, "исполнение без поданной строки")
    changes = {sid: integer(r, "field_3", f"{key}/{sid}", signed=True) for sid, r in fills.items()}
    old_count = integer(daily[signal], "position_count", key)
    archive_count = integer(daily[execution], "position_count", key)
    counts_match, post_count, affected = positions_after(
        prior, changes, old_count, archive_count, next_holdings if next_complete else None
    )
    buy = sell = fees = F(0)
    classes = dict.fromkeys(CLASSES, F(0))
    lines = []
    for sid in sorted(locals_.keys() | submitted.keys()):
        label = f"{key}/{sid}"
        lq, lp, sq, sp, match = compare_orders(locals_.get(sid), submitted.get(sid), label)
        row = dict(year=year, model=model, signal=signal, execution=execution, security_id=sid,
                   local_shares=lq, local_side=side(lq), local_limit_usd=lp,
                   submitted_shares=sq, submitted_side=side(sq), submitted_limit_usd=sp, local_match=match,
                   before_shares=prior.get(sid, 0) if len(prior) == old_count else prior.get(sid),
                   execution_status="NOT_SUBMITTED" if sq is None else "NO_FILL_ROW",
                   filled_shares=None, execution_price_usd=None, fee_usd=None, gross_usd=None, trade_class=None)
        if sid in fills:
            qty, fill = changes[sid], fills[sid]
            price, fee = amount(fill, "field_4", label), amount(fill, "field_5", label)
            require(sq is not None and sp is not None and qty == sq and qty != 0
                    and price > 0 and (price - sp) * qty <= 0, label, "количество или цена расходятся с подачей")
            gross = abs(qty) * price
            require(fee == gross * FEE_RATE, label, "комиссия расходится с 3 б.п. номинала")
            category = trade_class(prior.get(sid, 0), qty, counts_match and next_complete and sid not in affected)
            classes[category] += gross
            fees += fee
            if qty > 0:
                buy += gross
            else:
                sell += gross
            row.update(execution_status="FILLED", filled_shares=qty, execution_price_usd=price,
                       fee_usd=fee, gross_usd=gross, trade_class=category)
        lines.append(row)
    mark = daily[execution]
    nav_close = amount(mark, "nav_usd", key)
    require(nav_close > 0 and amount(mark, "unsettled_sales_usd", key) == sell * (1 - FEE_RATE),
            key, "NAV или выручка закрытия расходится с исполнениями")
    pure_start = signal == f"{int(year)-1}-12-31" and counts_match and old_count == 0 and sell == 0
    pre = None
    proof = "ASSUME_EXECUTION_PRICE_EQUALS_MARK"
    if pure_start:
        entered = amount(daily[signal], "settled_cash_usd", key)
        if (entered == amount(daily[signal], "nav_usd", key) and amount(mark, "marked_positions_usd", key) == buy
                and amount(mark, "dividend_receivables_usd", key) == 0
                and amount(mark, "settled_cash_usd", key) == entered - buy - fees
                and nav_close + fees == entered):
            pre, proof = entered, "INITIAL_CASH_RECONCILED"
    next_status = "NO_NEXT_SIGNAL" if next_holdings is None else "MATCH" if next_complete and not affected else "UNKNOWN"
    checks = dict(
        local_lines=len(locals_), local_buy=sum(r["local_side"] == "BUY" for r in lines),
        local_sell=sum(r["local_side"] == "SELL" for r in lines), submitted_lines=len(submitted),
        submitted_buy=sum(r["submitted_side"] == "BUY" for r in lines), submitted_sell=sum(r["submitted_side"] == "SELL" for r in lines),
        local_different=sum(r["local_match"] != "MATCH" for r in lines), filled_lines=len(fills),
        no_fill_rows=len(submitted) - len(fills), positions_saved=len(prior), signal_positions=old_count,
        execution_positions_inferred=post_count, execution_positions_saved=archive_count,
        next_signal_quantity_status=next_status,
        next_signal_quantity_differences=len(affected) if next_complete else None,
        classification_status="MATCH" if counts_match and next_complete and not affected else "UNKNOWN",
    )
    return Batch(signal, execution, buy, sell, fees, nav_close, pre, proof, classes, checks), lines


def archived_books(data):
    all_groups = {name: group(rows, "year", "model") for name, rows in data.items()}
    keys = [(year, model) for year in YEARS for model in MODELS]
    for name in all_groups:
        require(set(all_groups[name]) <= set(keys), name, "строки вне девяти закрепленных книг")
    books, comparisons = [], []
    for year, model in keys:
        key = year, model
        label = f"{year}/{model}"
        rows = {name: groups[key] for name, groups in all_groups.items()}
        require(len(rows["books"]) == len(rows["fields"]) == 1, label, "нет однозначной описи книги", "UNKNOWN")
        info, fields = rows["books"][0], rows["fields"][0]
        require(info["status"] == fields["source_status"], label, "архивные статусы расходятся")
        daily = unique(rows["daily"], "date", f"{label}/daily")
        dates = sorted(daily)
        start, end = f"{int(year)-1}-12-31", f"{year}-12-31"
        require(bool(dates) and (dates[0], dates[-1]) == (start, end) and len(dates) == int(fields["dates"]),
                label, "неполный годовой календарь", "UNKNOWN")
        nav = {day: amount(daily[day], "nav_usd", f"{label}/{day}") for day in dates}
        require(nav[start] == 100_000 and all(value > 0 for value in nav.values()), label, "неверная исходная оценка")
        require(all(nav[day] == sum(amount(daily[day], field, f"{label}/{day}") for field in (*ARCHIVE_CASH, "marked_positions_usd"))
                    for day in dates), label, "не сводятся дневные денежные компоненты")
        signal_rows = unique(rows["signals"], "signal", f"{label}/signals")
        packet = unique(rows["packets"], "date", f"{label}/packets")
        signals = sorted(signal_rows)
        following = dict(zip(dates, dates[1:]))
        require(len(signals) == 12 and signals[0] == start and set(signals) == set(packet)
                and set(signals) <= set(following), label, "не совпадают даты сигналов и пакетов", "UNKNOWN")
        for day in signals:
            require(all(amount(signal_rows[day], field, f"{label}/{day}") == amount(daily[day], field, f"{label}/{day}")
                        for field in ("nav_usd", *ARCHIVE_CASH)), f"{label}/{day}", "оценки сигнала и закрытия расходятся")
        local, submit, fills, positions = (
            group(rows[name], column) for name, column in (
                ("local", "signal"), ("orders", "date"), ("fills", "date"), ("positions", "signal"))
        )
        require((local.keys() | submit.keys() | positions.keys()) <= {(day,) for day in signals}
                and fills.keys() <= {(following[day],) for day in signals}, label, "строки вне дат партий")
        holdings = {}
        for signal in signals:
            holdings[signal] = {sid: integer(row, "position", f"{label}/{signal}/{sid}")
                                for sid, row in unique(positions[signal,], "security_id", label).items()}
            require(all(qty > 0 for qty in holdings[signal].values()), f"{label}/{signal}", "недопустимый остаток")
        batches = []
        for signal, next_signal in zip(signals, [*signals[1:], None], strict=True):
            execution = following[signal]
            next_holdings = holdings[next_signal] if next_signal is not None else None
            next_complete = next_signal is None or len(holdings[next_signal]) == int(daily[next_signal]["position_count"])
            batch, detail = archive_package(
                year, model, signal, execution, daily, holdings[signal], next_holdings, next_complete,
                unique(local[signal,], "security_id", label), unique(submit[signal,], "security_id", label),
                unique(fills[execution,], "security_id", label), packet[signal],
            )
            batches.append(batch)
            comparisons.extend(detail)
        require(len(rows["orders"]) == int(fields["orders"]) == int(info["summary_submitted_lines"])
                and len(rows["fills"]) == int(fields["fills"]) == int(info["summary_filled_lines"]),
                label, "нет сверки числа подач и исполнений")
        require(sum(b.gross for b in batches) == amount(info, "accounting_traded_notional_usd", label)
                and sum(b.fees for b in batches) == amount(info, "accounting_fees_usd", label), label, "нет сверки оборота и комиссии")
        books.append(Book(ARCHIVE, year, model, nav, tuple(batches), info["status"],
                          amount(info, "summary_traded_notional_over_mean_nav", label)))
    return books, comparisons


def r68_books(data):
    grouped = {name: group(rows, "model") for name, rows in data.items()}
    books = []
    for model in MODELS:
        label = f"R68/{model}"
        daily = unique(grouped["accounts"][model,], "date", f"{label}/accounts")
        dates = sorted(daily)
        require(bool(dates) and len(dates) == 253 and (dates[0], dates[-1]) == ("2019-12-31", COMMON_END),
                label, "неполный календарь R68", "UNKNOWN")
        nav = {day: amount(daily[day], "nav_micro", f"{label}/{day}") / 1_000_000 for day in dates}
        require(nav[dates[0]] == 100_000 and all(value > 0 for value in nav.values()), label, "неверная исходная оценка R68")
        following = dict(zip(dates, dates[1:]))
        packets = unique(grouped["batches"][model,], "signal", f"{label}/batches")
        orders = group(grouped["orders"][model,], "signal")
        require(len(packets) == 12 and set(packets) <= set(following) and orders.keys() <= {(s,) for s in packets},
                label, "неполный набор партий R68", "UNKNOWN")
        batches = []
        for signal, batch in sorted(packets.items()):
            key = f"{label}/{signal}"
            execution = batch["execution"]
            require(execution == following[signal], key, "исполнение вне следующей сессии")
            selected = unique(orders[signal,], "security_id", key)
            require(len(selected) == int(batch["lines"]), key, "неполный набор заявок R68", "UNKNOWN")
            buy = sell = fees = F(0)
            classes = dict.fromkeys(CLASSES, F(0))
            filled = 0
            for sid, row in selected.items():
                item = f"{key}/{sid}"
                qty = integer(row, "filled", item, signed=True)
                sent = integer(row, "sent", item, signed=True)
                held = integer(row, "held", item)
                fee = amount(row, "fee_micro", item) / 1_000_000
                require(row["execution"] == execution and sent != 0 and qty * sent >= 0 and abs(qty) <= abs(sent)
                        and held + qty >= 0, item, "не согласуются даты или количества R68")
                if qty == 0:
                    require(fee == 0, item, "комиссия при отсутствии исполнения")
                    continue
                price = amount(row, "close_cents", item)
                limit = amount(row, "limit_cents", item)
                gross = abs(qty) * price / 100
                require(price > 0 and (price - limit) * qty <= 0 and fee == gross * FEE_RATE, item, "цена или комиссия R68")
                classes[trade_class(held, qty)] += gross
                fees += fee
                filled += 1
                if qty > 0:
                    buy += gross
                else:
                    sell += gross
            current = daily[execution]
            incoming_change = sum((amount(current, field, key) for field in ("price_micro", "earned_micro")), F(0))
            nav_by_previous = nav[signal] + incoming_change / 1_000_000
            cash_stock = sum((amount(current, field, key) for field in (*CURRENT_CASH, "stock_micro")), F(0)) / 1_000_000
            require(nav[execution] == cash_stock and nav[execution] + fees == nav_by_previous
                    and (buy + sell) * 1_000_000 == amount(current, "turnover_micro", key)
                    and fees * 1_000_000 == amount(current, "cost_micro", key), key, "не сходятся знаменатель или оборот R68")
            checks = dict(submitted_lines=len(selected), filled_lines=filled, no_fill_rows=len(selected)-filled,
                          classification_status="MATCH")
            batches.append(Batch(signal, execution, buy, sell, fees, nav[execution], nav_by_previous,
                                 "PRIOR_NAV_PLUS_REVALUATION_AND_RIGHTS", classes, checks))
        books.append(Book(CURRENT, "2020", model, nav, tuple(batches), "PLAN_CLOSE_3"))
    return books
