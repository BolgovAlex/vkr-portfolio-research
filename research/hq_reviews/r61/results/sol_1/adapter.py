"""Показатели трех книг на общем участке принятого календаря США"""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[5]
SCHEDULE = "research/hq_reviews/r59/kit/schedule.json"
SCHEDULE_HASH = "5811f3f774ee3fdc92be80b319434a1eb637ec91e572e15f5948edf5833becb6"
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
MICRO = 1_000_000
BP = 10_000
LOG_STEP = Decimal("1e-18")
BALANCES = ("settled", "unsettled", "rights", "equity", "nav")
DAILY_FIELDS = ("book", "date", *(f"archive_{part}_usd" for part in BALANCES))
LOG_FIELDS = {
    "signals": ("model", "signal", "security_id", "held_shares", "mark_usd", "rule", "target", "raw", "sent", "limit_usd"),
    "submitted": ("model", "signal", "execution", "security_id", "held_at_signal", "signed_order", "signal_mark_usd",
                  "order_limit_usd"),
    "fills": ("model", "signal", "execution", "security_id", "archived_fill", "fill_price_usd", "commission_usd"),
}


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.issue = {"key": key, "reason": reason}


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(status, key, reason)


def number(text, key):
    try:
        return F(text)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        raise Refusal("STOP", key, "ожидается точное число") from None


def whole(text, key):
    value = number(text, key)
    require(value.denominator == 1, key, "ожидается целое количество акций")
    return value.numerator


def iso_day(text, key):
    try:
        if isinstance(text, str) and date.fromisoformat(text).isoformat() == text:
            return text
    except ValueError:
        pass
    raise Refusal("STOP", key, "ожидается дата YYYY-MM-DD")


def calendar():
    path = ROOT / SCHEDULE
    require(path.is_file(), SCHEDULE, "нет закрепленного календаря", "UNKNOWN")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == SCHEDULE_HASH, SCHEDULE, "другой SHA-256 календаря")
    slots = [r for r in json.loads(raw) if r["path"] == "nominal" and r["model"] == "M"]
    dates = [slots[0]["signal"]]
    executions = {}
    for row in slots:
        signal, days = row["signal"], row["days"]
        require(days and signal == dates[-1] and row["authorization"] == "NOT_GRANTED", SCHEDULE, "иная сетка окон")
        executions[signal] = days[0]
        dates.extend(days)
    require(len(executions) == 12 and len(dates) == 253 and dates == sorted(set(dates)),
            SCHEDULE, "ожидаются 12 сигналов и 252 перехода")
    return dates, executions


@dataclass(frozen=True)
class Day:
    nav: F
    equity: F
    outstanding_rights: F | None = None


@dataclass(frozen=True)
class Trades:
    bought: F | None = None
    sold: F | None = None
    fee: F | None = None
    submitted: int | None = None
    filled: int | None = None
    rejected: int | None = None
    partial: int | None = None


NO_TRADES = Trades(F(0), F(0), F(0), 0, 0, 0, 0)


def dated_csv_rows(file, columns, key, date_field, end):
    """Проверить даты во всей таблице, за концом среза оставить только дату"""
    try:
        with file.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, [])
            require(len(header) == len(set(header)) and set(columns) <= set(header),
                    key, "другой заголовок таблицы")
            date_column = header.index(date_field)
            for fields in reader:
                if not fields:
                    continue
                today = iso_day(fields[date_column] if date_column < len(fields) else None, key)
                row = dict(zip(header, fields, strict=True)) if today <= end and len(fields) == len(header) else None
                yield today, row
    except FileNotFoundError:
        raise Refusal("UNKNOWN", key, "нет таблицы") from None
    except (UnicodeError, csv.Error):
        raise Refusal("STOP", key, "неверный CSV") from None


def read_balance(row, model, today):
    key = f"{model}/daily/{today}"
    require(row["book"] == model, key, "закрытие другой книги")
    cash, pending, rights, equity, nav = [number(row[f"archive_{part}_usd"], key) * MICRO for part in BALANCES]
    require(min(cash, pending, rights, equity) >= 0 and nav > 0 and nav == cash + pending + rights + equity,
            key, "NAV не согласован с компонентами закрытия")
    return Day(nav, equity, rights)


def daily_index(file, key, expected, end):
    """Проверить ключи дат до разбора денежных остатков"""
    rows, conflicts, latest = {}, {}, ""
    try:
        for today, row in dated_csv_rows(file, DAILY_FIELDS, key, "date", end):
            if today > end:
                latest = max(latest, today)
                continue
            if today <= latest:
                reason = "повторное закрытие" if today in rows else "нарушен порядок закрытий"
            elif today not in expected:
                reason = "закрытие вне календаря среза"
            elif row is None:
                reason = "нарушен состав полей закрытия"
            else:
                rows[today] = row
                latest = today
                continue
            conflicts.setdefault(today, Refusal("STOP", f"{key}/{today}", reason))
            latest = max(latest, today)
    except Refusal as error:
        return rows, conflicts, error
    return rows, conflicts, None


def common_panel(folder, expected):
    """Принять общий префикс строго до первого пропуска или спорной даты"""
    expected_dates = set(expected)
    indexed, conflicts, unreadable = {}, [], {}
    for model in BOOKS:
        rows, dated, error = daily_index(folder / model / "daily.csv", f"{model}/daily", expected_dates, expected[-1])
        indexed[model] = rows
        conflicts.extend(dated.items())
        if error is not None:
            unreadable[model] = error

    conflicts.sort(key=lambda item: item[0])
    cutoff = conflicts[0][0] if conflicts else None
    issues = [error for _, error in conflicts] + list(unreadable.values())
    problem_keys = {item.issue["key"] for item in issues}
    panel: dict[str, dict[str, Day]] = {model: {} for model in BOOKS}
    dates = []
    for today in expected:
        if cutoff is not None and today > cutoff:
            break
        missing = [model for model in BOOKS if today not in indexed[model]]
        for model in missing:
            key = f"{model}/daily/{today}"
            if model not in unreadable and key not in problem_keys:
                issues.append(Refusal("UNKNOWN", key, "нет ожидаемого закрытия"))
        if missing or today == cutoff:
            break
        try:
            day = {model: read_balance(indexed[model][today], model, today) for model in BOOKS}
        except Refusal as error:
            issues.append(error)
            break
        for model in BOOKS:
            panel[model][today] = day[model]
        dates.append(today)
    return dates, panel, issues


def order_index(folder, model, name, executions, end):
    id_date = "signal" if name == "signals" else "execution"
    key = f"{model}/{name}"
    table: dict[str, dict[str, dict[str, str]]] = {}
    active = {signal: day for signal, day in executions.items() if day <= end}
    latest = ""
    for today, row in dated_csv_rows(folder / model / f"{name}.csv", LOG_FIELDS[name], key, id_date, end):
        if today > end:
            latest = max(latest, today)
            continue
        if row is None or today < latest:
            raise Refusal("STOP", f"{key}/{today}", "нарушены состав полей или календарный порядок")
        latest = today
        signal, sid = row["signal"], row["security_id"]
        if name == "signals" and signal in executions and executions[signal] > end:
            continue
        item = f"{key}/{signal}/{sid}"
        require(row["model"] == model and bool(sid) and signal in active, item, "строка вне состава окна")
        if name != "signals":
            require(row["execution"] == active[signal], item, "исполнение вне первой сессии")
        group = table.setdefault(signal, {})
        require(sid not in group, item, "повтор записи")
        group[sid] = row
    return table


def require_keys(expected, observed, key):
    extra = sorted(observed.keys() - expected.keys())
    if extra:
        raise Refusal("STOP", f"{key}/{extra[0]}", "лишний выпуск")
    missing = sorted(expected.keys() - observed.keys())
    if missing:
        raise Refusal("UNKNOWN", f"{key}/{missing[0]}", "нет записи выпуска")


def trade_totals(model, signal, signals, orders, fills):
    base = f"{model}/{signal}"
    require(bool(signals), f"{base}/signals", "отсутствует решение окна", "UNKNOWN")
    submitted = {sid: value for sid, row in signals.items()
                 if (value := whole(row["sent"], f"{base}/signals/{sid}")) != 0}
    require_keys(submitted, orders, f"{base}/submitted")
    require_keys(orders, fills, f"{base}/fills")
    bought, sold, fees = F(0), F(0), F(0)
    filled, rejected, partial = 0, 0, 0
    for sid, quantity in submitted.items():
        key = f"{base}/fills/{sid}"
        order, fill = orders[sid], fills[sid]
        limit = number(order["order_limit_usd"], f"{base}/submitted/{sid}")
        require(whole(order["signed_order"], key) == quantity and limit > 0
                and limit == number(signals[sid]["limit_usd"], key), key, "подача расходится с решением")
        actual = whole(fill["archived_fill"], key)
        fee = number(fill["commission_usd"], key) * MICRO
        require(actual * quantity >= 0 and abs(actual) <= abs(quantity) and fee >= 0, key,
                "противоречивое количество, знак или комиссия")
        if actual == 0:
            require(fee == 0, key, "комиссия при полном отказе")
            rejected += 1
            continue
        price = number(fill["fill_price_usd"], key)
        require(price > 0 and (price <= limit if actual > 0 else price >= limit), key, "цена вне лимита")
        notional = abs(actual) * price * MICRO
        if actual > 0:
            bought += notional
        else:
            sold += notional
        fees += fee
        filled += 1
        partial += int(actual != quantity)
    return Trades(bought, sold, fees, len(submitted), filled, rejected, partial)


def trades_for_book(folder, model, dates, executions):
    active = {day: signal for signal, day in executions.items() if day in dates}
    flows = {day: NO_TRADES for day in dates[1:] if day not in active}
    issues = []
    if not active:
        return flows, issues
    try:
        signals, orders, fills = (order_index(folder, model, name, executions, dates[-1]) for name in LOG_FIELDS)
    except Refusal as error:
        return flows, [error]
    for day, signal in active.items():
        try:
            flows[day] = trade_totals(model, signal, signals.get(signal, {}), orders.get(signal, {}), fills.get(signal, {}))
        except Refusal as error:
            issues.append(error)
    return flows, issues


def rights_amount(entries, key, today, kind):
    require(isinstance(entries, list), key, "ожидается список прав")
    seen, amount = set(), F(0)
    for item in entries:
        require(isinstance(item, dict), key, "ожидается запись права")
        sid, origin = item.get("security_id"), item.get("origin")
        require(isinstance(sid, str) and bool(sid), key, "нет выпуска права")
        issued = iso_day(origin, key)
        event = (sid, issued)
        require(event not in seen and issued <= today and (kind != "earned" or issued == today), key,
                "повтор права или неверная дата начисления")
        seen.add(event)
        value = number(item.get("amount_micro"), key)
        require(value >= 0, key, "отрицательное требование")
        amount += value
    return amount


def earnings_from_journal(folder, dates, panel):
    path = folder / "rights.json"
    earned: dict[tuple[str, str], F] = {}
    if not path.is_file():
        return earned, [], [{"key": "rights.json", "reason": "нет проводок начислений и выплат"}]
    problems, diagnostics = [], []
    try:
        rows = json.loads(path.read_bytes())
        require(isinstance(rows, list), "rights.json", "ожидается список дневных проводок")
        end = dates[-1]
        seen_future = False
        dated_rows = []
        first_return = None
        for row in rows:
            require(isinstance(row, dict), "rights.json", "неверная структура проводки")
            today = iso_day(row.get("date"), "rights.json")
            if today > end:
                seen_future = True
            elif seen_future:
                if first_return is None or today < first_return[0]:
                    first_return = today, row.get("model")
            else:
                dated_rows.append((today, row))
        if first_return is not None:
            today, model = first_return
            problems.append(Refusal("STOP", f"{model}/rights/{today}", "проводка вернулась к дате среза"))

        previous_day = dict(zip(dates[1:], dates, strict=False))
        for today, row in dated_rows:
            if first_return is not None and today >= first_return[0]:
                continue
            model = row.get("model")
            key = f"{model}/rights/{today}"
            require(model in BOOKS and today in previous_day and (model, today) not in earned,
                    key, "лишняя или повторная запись книги и сессии")
            grant, paid, left = (rights_amount(row.get(name), f"{key}/{name}", today, name)
                                 for name in ("earned", "paid", "rights"))
            before = panel[model][previous_day[today]].outstanding_rights
            after = panel[model][today].outstanding_rights
            require(before is not None and left == after == before + grant - paid, key,
                    "проводки прав не восстанавливают остаток")
            earned[model, today] = grant
        missing = [(model, day) for day in dates[1:] if first_return is None or day < first_return[0]
                   for model in BOOKS if (model, day) not in earned]
        if missing:
            model, today = missing[0]
            diagnostics.append(dict(key=f"{model}/rights/{today}", reason="нет строки проводок за сессию"))
    except Refusal as error:
        problems.append(error)
    except (UnicodeError, ValueError):
        problems.append(Refusal("STOP", "rights.json", "неверный JSON проводок"))
    return earned, problems, diagnostics


def log_bp(ratio):
    with localcontext() as ctx:
        ctx.prec = 80
        ctx.rounding = ROUND_HALF_EVEN
        return ((Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln() * BP).quantize(LOG_STEP)


def complete_sum(values):
    values = list(values)
    if any(v is None for v in values):
        return None
    return sum(v for v in values if v is not None)


def one_book(dates, days, trades, earned) -> dict[str, Any]:
    start = peak = drawdown_peak = trough = dates[0]
    peak_nav = days[start].nav
    maximum_drawdown = F(0)
    start_nav = peak_nav
    daily = []
    for i, today in enumerate(dates):
        day = days[today]
        previous = days[dates[i - 1]] if i else None
        if day.nav > peak_nav:
            peak_nav, peak = day.nav, today
        drawdown = (peak_nav - day.nav) / peak_nav
        if drawdown > maximum_drawdown:
            maximum_drawdown, drawdown_peak, trough = drawdown, peak, today
        trade = trades.get(today, Trades()) if i else NO_TRADES
        price = grant = residual = F(0) if i == 0 else None
        if previous is not None:
            if trade.bought is not None and trade.sold is not None:
                price = day.equity - previous.equity - trade.bought + trade.sold
            grant = earned.get(today)
            identified = sum(v for v in (price, grant) if v is not None)
            if trade.fee is not None:
                identified -= trade.fee
            residual = day.nav - previous.nav - identified
        daily.append(dict(date=today, nav_micro=day.nav, equity_micro=day.equity,
                          simple_day=None if previous is None else day.nav / previous.nav - 1,
                          log_to_date_bp=log_bp(day.nav / start_nav), drawdown=drawdown, running_peak=peak,
                          price_micro=price, earned_micro=grant, commission_micro=trade.fee, buy_micro=trade.bought,
                          sell_micro=trade.sold, unattributed_micro=residual, submitted=trade.submitted, filled=trade.filled,
                          rejected=trade.rejected, partial=trade.partial))
    totals = {field: complete_sum(row[field] for row in daily) for field in (
        "price_micro", "earned_micro", "commission_micro", "buy_micro", "sell_micro", "submitted", "filled", "rejected", "partial",
    )}
    change = days[dates[-1]].nav - start_nav
    # При неполном наборе потоков остаток считается после вкладов, известных по отдельным строкам
    unclassified = sum(row["unattributed_micro"] for row in daily)
    gross = None if totals["buy_micro"] is None or totals["sell_micro"] is None else totals["buy_micro"] + totals["sell_micro"]
    return dict(start=start, end=dates[-1], transitions=len(dates) - 1, start_nav_micro=start_nav,
                end_nav_micro=days[dates[-1]].nav, change_micro=change, simple_return=change / start_nav,
                log_growth_bp=log_bp(days[dates[-1]].nav / start_nav), drawdown=maximum_drawdown,
                peak=drawdown_peak, trough=trough,
                gross_turnover_micro=gross, gross_turnover=None if gross is None else gross / start_nav,
                decomposition_status="OK" if all(totals[f] is not None for f in ("price_micro", "earned_micro", "commission_micro"))
                else "UNKNOWN", unattributed_micro=unclassified, **totals, daily=daily)


def break_even(left_nav, right_nav, left_gross, right_gross) -> dict[str, Any]:
    if left_gross is None or right_gross is None:
        return dict(status="UNKNOWN", reason="нет полного оборота обеих книг")
    gap, turnover_gap = F(left_nav) - F(right_nav), F(left_gross) - F(right_gross)
    # Стоимость обеих книг должна оставаться положительной
    gross = [(nav, value) for nav, value in ((left_nav, left_gross), (right_nav, right_gross)) if value > 0]
    upper = min((BP * F(nav) / F(value) for nav, value in gross), default=None)
    if turnover_gap == 0:
        return dict(status="OK", kind="ALL_ADMISSIBLE" if gap == 0 else "NONE", upper_exclusive_bp=upper,
                    reason="равный валовой оборот")
    crossing = BP * gap / turnover_gap
    if crossing < 0:
        return dict(status="OK", kind="NONE", reason="равенство требует отрицательной надбавки",
                    algebraic_bp=crossing, upper_exclusive_bp=upper)
    if upper is not None and crossing >= upper:
        return dict(status="OK", kind="NONE", reason="при равенстве стоимость неположительна",
                    algebraic_bp=crossing, upper_exclusive_bp=upper)
    return dict(status="OK", kind="UNIQUE", additional_fee_bp=crossing, upper_exclusive_bp=upper,
                common_end_micro=F(left_nav) - crossing * F(left_gross) / BP)


def difference(a, b):
    return None if a is None or b is None else a - b


def window_gap(left, right, start, end):
    a = [row for row in left if start < row["date"] <= end]
    b = [row for row in right if start < row["date"] <= end]
    fee = difference(complete_sum(row["commission_micro"] for row in a), complete_sum(row["commission_micro"] for row in b))
    gross = difference(complete_sum(row[field] for row in a for field in ("buy_micro", "sell_micro")),
                       complete_sum(row[field] for row in b for field in ("buy_micro", "sell_micro")))
    price = difference(complete_sum(row["price_micro"] for row in a), complete_sum(row["price_micro"] for row in b))
    earned = difference(complete_sum(row["earned_micro"] for row in a), complete_sum(row["earned_micro"] for row in b))
    return dict(commission_gap_micro=fee, commission_effect_micro=None if fee is None else -fee,
                gross_turnover_gap_micro=gross, additional_1bp_effect_micro=None if gross is None else -gross / BP,
                price_gap_micro=price, earned_gap_micro=earned)


def pair_report(left, right, signals) -> dict[str, Any]:
    n1, n2 = left["end_nav_micro"], right["end_nav_micro"]
    g1, g2 = left["gross_turnover_micro"], right["gross_turnover_micro"]
    fee_gap = difference(left["commission_micro"], right["commission_micro"])
    turnover_gap = difference(g1, g2)
    daily1 = {row["date"]: row["nav_micro"] for row in left["daily"]}
    daily2 = {row["date"]: row["nav_micro"] for row in right["daily"]}
    boundaries = [left["start"], *(day for day in signals if left["start"] < day < left["end"])]
    if left["end"] != left["start"]:
        boundaries.append(left["end"])
    ratio_product, rows = F(1), []
    total_ratio = (n1 / left["start_nav_micro"]) / (n2 / right["start_nav_micro"])
    for a, b in zip(boundaries, boundaries[1:], strict=False):
        ratio = (daily1[b] / daily1[a]) / (daily2[b] / daily2[a])
        ratio_product *= ratio
        change_gap = (daily1[b] - daily1[a]) - (daily2[b] - daily2[a])
        rows.append(dict(start=a, end=b, log_growth_gap_bp=log_bp(ratio), change_gap_micro=change_gap,
                         **window_gap(left["daily"], right["daily"], a, b)))
    require(ratio_product == total_ratio, "pairs/log", "отношения частей не восстановили итог")
    exact_log = log_bp(total_ratio)
    with localcontext() as ctx:
        ctx.prec = 80
        residual = sum((row["log_growth_gap_bp"] for row in rows), Decimal(0)) - exact_log
        require(abs(residual) <= LOG_STEP * (len(rows) + 1), "pairs/log", "ошибка округления превысила границу")
    nav_gap = n1 - n2
    return dict(final_nav_gap_micro=nav_gap, prefee_nav_gap_micro=None if fee_gap is None else nav_gap + fee_gap,
                commission_gap_micro=fee_gap, commission_effect_micro=None if fee_gap is None else -fee_gap,
                gross_turnover_gap_micro=turnover_gap, additional_1bp_effect_micro=None if turnover_gap is None else -turnover_gap / BP,
                price_gap_micro=difference(left["price_micro"], right["price_micro"]),
                earned_gap_micro=difference(left["earned_micro"], right["earned_micro"]),
                log_growth_gap_bp=exact_log, log_sum_residual_bp=residual, windows=rows, break_even=break_even(n1, n2, g1, g2))


def metrics(dates, signals, panel, trades, earnings):
    accounts = {m: one_book(dates, panel[m], trades[m], {day: earnings[m, day] for day in dates if (m, day) in earnings})
                for m in BOOKS}
    discrepancies = []
    for model, account in accounts.items():
        for row in account["daily"][1:]:
            complete = all(row[field] is not None for field in ("price_micro", "earned_micro", "commission_micro"))
            if complete and row["unattributed_micro"] != 0:
                discrepancies.append(Refusal("STOP", f"{model}/decomposition/{row['date']}",
                                             "проводки не восстанавливают изменение NAV"))
                account["decomposition_status"] = "STOP"
                break
    pairs = {f"{a}-{b}": pair_report(accounts[a], accounts[b], signals) for a, b in PAIRS}
    return accounts, pairs, discrepancies


def serial(value: Any) -> Any:
    if isinstance(value, F):
        return value.numerator if value.denominator == 1 else str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {key: serial(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [serial(item) for item in value]
    return value


def measure(folder: Path, end: str) -> dict[str, Any]:
    try:
        folder = Path(folder)
        planned, executions = calendar()
        require(iso_day(end, "end") in planned, "end", "дата вне календаря 2020")
        dates, panel, issues = common_panel(folder, [day for day in planned if day <= end])
        if not dates:
            status = "STOP" if any(item.status == "STOP" for item in issues) else "UNKNOWN"
            return dict(status=status, issues=[item.issue for item in issues], last_common=None, requested_end=end)
        trades = {}
        for model in BOOKS:
            trades[model], errors = trades_for_book(folder, model, dates, executions)
            issues.extend(errors)
        earnings, errors, diagnostics = earnings_from_journal(folder, dates, panel) if len(dates) > 1 else ({}, [], [])
        accounts, pairs, discrepancies = metrics(dates, executions, panel, trades, earnings)
        issues.extend(errors)
        issues.extend(discrepancies)
        status = "STOP" if any(item.status == "STOP" for item in issues) else "UNKNOWN" if issues else "OK"
        return serial(dict(status=status, last_common=dates[-1], requested_end=end, accounts=accounts, pairs=pairs,
                           issues=[item.issue for item in issues], diagnostics=diagnostics))
    except Refusal as error:
        return dict(status=error.status, issues=[error.issue], last_common=None, requested_end=end)
    except OSError as error:
        return dict(status="STOP", issues=[{"key": "files", "reason": error.strerror or "ошибка чтения"}],
                    last_common=None, requested_end=end)
