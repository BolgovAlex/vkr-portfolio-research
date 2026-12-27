"""Атрибуция сохраненного счета на общем участке трех книг США"""

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
from pathlib import Path
from typing import Any, NamedTuple


ROOT = Path(__file__).resolve().parents[5]
CALENDAR = "research/hq_reviews/r25/inputs/sessions.csv"
CALENDAR_HASH = "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b"
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
BALANCES = ("cash", "rights", "pending", "equity")
FLOWS = ("price", "earned", "fee", "buy", "sell")
DAILY_AMOUNTS = (*BALANCES, "nav", *FLOWS)
SCHEMAS = {
    "daily": ("model", "date", *DAILY_AMOUNTS),
    "positions": ("model", "date", "security_id", "shares", "cents"),
    "orders": ("model", "signal", "date", "security_id", "order", "limit_cents", "close_cents", "fill", "fee_micro"),
    "events": ("model", "date", "security_id", "origin", "action", "amount_micro"),
}
KEY_FIELDS = {"daily": (), "positions": ("security_id",), "orders": ("security_id",),
              "events": ("security_id", "origin", "action")}
MICRO_PER_CENT = 10_000
MICRO_PER_USD = 1_000_000
BP = 10_000
LOG_QUANTUM = D("1e-18")
LOG_PRECISION = 80
COMPONENTS = ("price", "earned", "commission", "net")
VALUES = tuple(f"{part}_{unit}" for part in COMPONENTS for unit in ("micro", "log_bp"))
ZERO = {field: D(0) if field.endswith("_bp") else 0 for field in VALUES}
MISSING = {"", "UNKNOWN", None}


class Defect(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Defect(status, key, reason)


def iso_day(value: str | None, key: str) -> str:
    try:
        if value is not None and date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise Defect("STOP", key, "ожидается дата YYYY-MM-DD")


def integer(value, key):
    need(value not in MISSING, key, "нет необходимого значения", "UNKNOWN")
    try:
        return int(value)
    except (ValueError, TypeError):
        raise Defect("STOP", key, "ожидается целое число") from None


class Schedule(NamedTuple):
    dates: tuple[str, ...]
    signal: dict[str, str]
    first: dict[str, str]
    last: dict[str, str]


def calendar():
    path = ROOT / CALENDAR
    need(path.is_file(), CALENDAR, "нет закрепленного календаря", "UNKNOWN")
    raw = path.read_bytes()
    need(sha256(raw).hexdigest() == CALENDAR_HASH, CALENDAR, "другой SHA-256 календаря")
    rows = list(csv.DictReader(raw.decode("utf-8").splitlines()))
    dates = (rows[0]["signal"], *(row["date"] for row in rows))
    signals = {row["date"]: row["signal"] for row in rows}
    first, last = {}, {}
    for previous, today in zip(dates, dates[1:], strict=False):
        signal = signals[today]
        if signal not in first:
            need(previous == signal, CALENDAR, "разрыв между окнами")
            first[signal] = today
        last[signal] = today
    need(len(dates) == 253 and list(dates) == sorted(set(dates)) and len(first) == 12,
         CALENDAR, "иная сетка сигналов и сессий")
    return Schedule(dates, signals, first, last)


def read_table(folder, name, end, calendar_dates, defects):
    """Проверить даты и ключи, значения в срезе разобрать в порядке календаря"""
    rows = defaultdict(lambda: defaultdict(dict))
    path = folder / f"{name}.csv"
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, [])
            need(len(header) == len(set(header)) and set(header) == set(SCHEMAS[name]),
                 path.name, "другой заголовок таблицы")
            date_col = header.index("date")
            for fields in reader:
                if not fields:
                    continue
                today = iso_day(fields[date_col] if date_col < len(fields) else None, f"{path.name}/date")
                if today > end:
                    continue
                key = f"{path.name}/{today}"
                try:
                    need(today in calendar_dates, key, "дата вне календаря")
                    need(len(fields) == len(header), key, "нарушен состав полей")
                    row = dict(zip(header, fields, strict=True))
                    model = row["model"]
                    suffix = tuple(row[field] for field in KEY_FIELDS[name])
                    key = "/".join((name, model, today, *suffix))
                    need(model in BOOKS and all(suffix), key, "другой состав ключа")
                    day = rows[today][model]
                    need(suffix not in day, key, "повтор ключа")
                    day[suffix] = row
                except Defect as error:
                    defects[today].append(error)
    except FileNotFoundError:
        raise Defect("UNKNOWN", path.name, "нет таблицы") from None
    except (UnicodeError, csv.Error):
        raise Defect("STOP", path.name, "неверный CSV") from None
    return rows


class Position(NamedTuple):
    shares: int
    cents: int | None


class Order(NamedTuple):
    order: int
    fill: int
    close: int | None
    fee: int


NONE_HELD = Position(0, None)
NONE_SENT = Order(0, 0, None, 0)


def read_positions(rows, base):
    result = {}
    for (sid,), row in sorted(rows.items()):
        key = f"positions/{base}/{sid}"
        shares = integer(row["shares"], f"{key}/shares")
        cents = integer(row["cents"], f"{key}/cents")
        need(shares > 0 and cents > 0, key, "остаток и отметка должны быть положительными")
        result[sid] = Position(shares, cents)
    return result


def read_orders(rows, base, signal, first):
    result = {}
    for (sid,), row in sorted(rows.items()):
        key = f"orders/{base}/{sid}"
        need(first and row["signal"] == signal, key, "подача вне первой сессии своего сигнала")
        sent, fill, fee = (integer(row[field], f"{key}/{field}") for field in ("order", "fill", "fee_micro"))
        limit = integer(row["limit_cents"], f"{key}/limit_cents")
        close = None
        if fill or row["close_cents"] not in MISSING:
            close = integer(row["close_cents"], f"{key}/close_cents")
            need(close > 0, key, "цена исполнения должна быть положительной")
        need(sent != 0 and fill * sent >= 0 and abs(fill) <= abs(sent) and limit > 0 and fee >= 0,
             key, "противоречивое количество, лимит или комиссия")
        if fill:
            need(close is not None and (close - limit) * sent <= 0, key, "исполнение за лимитом")
        else:
            need(fee == 0, key, "комиссия при полном отказе")
        result[sid] = Order(sent, fill, close, fee)
    return result


def read_rights(rows, previous, base, today):
    rights = {}
    for (sid, origin, action), row in sorted(rows.items()):
        key = f"events/{base}/{sid}/{origin}/{action}"
        need(iso_day(origin, key) <= today, key, "право еще не возникло")
        if action == "PAY_AFTER_TRADE":
            continue
        need(action in {"EARN", "NO_HOLDING_UNKNOWN_TERMS"} and origin == today and sid not in rights,
             key, "неверная дата, вид или повтор начисления")
        held = previous.get(sid, NONE_HELD).shares
        if action == "NO_HOLDING_UNKNOWN_TERMS":
            need(held == 0, key, "нет условий для права по имеющимся акциям", "UNKNOWN")
            rights[sid] = 0, action
        else:
            amount = integer(row["amount_micro"], f"{key}/amount_micro")
            need(amount >= 0 and (held > 0 or amount == 0), key, "сумма не согласуется с количеством до сделки")
            rights[sid] = amount, action
    return rights


def log_growth(before, after):
    return BP * (D(after) / D(before)).ln()


def components(price, earned, fee, scale):
    amounts = (price, earned, -fee, price + earned - fee)
    return {f"{part}_{unit}": value
            for part, amount in zip(COMPONENTS, amounts, strict=True)
            for unit, value in (("micro", amount), ("log_bp", scale * amount))}


def action_of(before, after):
    if before == after:
        return "HOLD" if before else "NO_POSITION"
    if not before:
        return "OPEN"
    if not after:
        return "EXIT"
    return "ADD" if after > before else "REDUCE"


def security_rows(model, today, signal, previous, current, orders, rights, scale):
    result = []
    for sid in sorted(previous.keys() | current.keys() | orders.keys() | rights.keys()):
        old, new = previous.get(sid, NONE_HELD), current.get(sid, NONE_HELD)
        transaction = orders.get(sid, NONE_SENT)
        key = f"{model}/{today}/{sid}"
        expected = old.shares + transaction.fill
        if not new.shares and expected > 0:
            raise Defect("UNKNOWN", f"positions/{key}", "нет оценки сохранявшейся позиции или записи полного выхода")
        if sid not in orders and old.shares != new.shares:
            raise Defect("UNKNOWN", f"orders/{key}", "нет исполнения для изменения позиции")
        need(expected == new.shares, key, "исполненное количество не восстанавливает остаток")
        if transaction.close is not None and new.cents is not None:
            need(transaction.close == new.cents, key, "цена исполнения и отметка расходятся")
        close = new.cents if new.shares else transaction.close
        price = 0
        if old.shares:
            if old.cents is None or close is None:
                raise Defect("UNKNOWN", f"positions/{key}/cents", "нет цены для количества до исполнения")
            price = old.shares * (close - old.cents) * MICRO_PER_CENT
        earned, rights_status = rights.get(sid, (0, ""))
        notional = 0 if transaction.close is None else abs(transaction.fill) * transaction.close * MICRO_PER_CENT
        result.append(dict(
            model=model, date=today, signal=signal, security_id=sid, position_change=action_of(old.shares, new.shares),
            shares_before=old.shares, shares_after=new.shares, previous_cents=old.cents, close_cents=close,
            submitted=transaction.order, fill=transaction.fill, rights_status=rights_status,
            buy_micro=notional if transaction.fill > 0 else 0, sell_micro=notional if transaction.fill < 0 else 0,
            **components(price, earned, transaction.fee, scale),
        ))
    return result


def sum_values(rows):
    return {field: sum((row[field] for row in rows), ZERO[field]) for field in VALUES}


def reconcile(observed, expected, key, explanation):
    for field in VALUES:
        tolerance = LOG_QUANTUM if field.endswith("_bp") else 0
        need(abs(observed[field] - expected[field]) <= tolerance, f"{key}/{field}", explanation)


def book_day(model, today, schedule, day, previous_balance, previous):
    base = f"{model}/{today}"
    raw = day["daily"][()]
    balance = {field: integer(raw[field], f"daily/{base}/{field}") for field in DAILY_AMOUNTS}
    nav = balance["nav"]
    need(nav > 0 and min(balance[field] for field in BALANCES) >= 0
         and nav == sum(balance[field] for field in BALANCES), f"daily/{base}/nav", "состав NAV не согласован")
    need(min(balance[field] for field in ("earned", "fee", "buy", "sell")) >= 0,
         f"daily/{base}", "отрицательная сумма в поле без знака")
    current = read_positions(day["positions"], base)
    equity = sum(pos.shares * pos.cents * MICRO_PER_CENT for pos in current.values())
    if not current and balance["equity"]:
        raise Defect("UNKNOWN", f"positions/{base}", "нет разбивки положительной стоимости акций")

    signal = schedule.signal.get(today)
    if previous_balance is None:
        need(not day["orders"] and not day["events"] and all(balance[field] == 0 for field in FLOWS),
             f"daily/{base}", "на начальном снимке не должно быть потоков")
        need(equity == balance["equity"], f"positions/{base}/equity", "остатки не восстанавливают стоимость акций")
    before = previous_balance if previous_balance is not None else balance
    change = nav - before["nav"]
    growth = log_growth(before["nav"], nav)
    scale = growth / change if change else D(BP) / nav
    detail = []
    if previous_balance is not None:
        orders = read_orders(day["orders"], base, signal, bool(signal and schedule.first[signal] == today))
        rights = read_rights(day["events"], previous, base, today)
        detail = security_rows(model, today, signal, previous, current, orders, rights, scale)
        need(equity == balance["equity"], f"positions/{base}/equity", "остатки не восстанавливают стоимость акций")
        need(balance["earned"] == 0 or any(kind == "EARN" for _, kind in rights.values()),
             f"events/{base}", "нет разбивки положительного начисления", "UNKNOWN")
        needs_orders = balance["buy"] or balance["sell"] or balance["fee"]
        need(not needs_orders or orders, f"orders/{base}", "нет разбивки оборота или комиссии", "UNKNOWN")
        need(sum(row["buy_micro"] for row in detail) == balance["buy"]
             and sum(row["sell_micro"] for row in detail) == balance["sell"],
             f"orders/{base}", "номиналы не восстанавливают оборот")
        expected = components(balance["price"], balance["earned"], balance["fee"], scale)
        need(expected["net_micro"] == change, f"daily/{base}/change", "движение цены, права и комиссия не объясняют NAV")
        reconcile(sum_values(detail), expected, f"daily/{base}", "вклады выпусков не восстанавливают итог закрытия")
        need(abs(expected["net_log_bp"] - growth) <= LOG_QUANTUM, f"daily/{base}", "вклады не восстанавливают логарифм")
    daily = dict(model=model, date=today, signal=signal, nav_before_micro=before["nav"], nav_micro=nav,
                 cash_before_micro=before["cash"], equity_before_micro=before["equity"],
                 rights_before_micro=before["rights"], pending_before_micro=before["pending"],
                 log_bp_per_usd=scale * MICRO_PER_USD, **sum_values(detail))
    return daily, detail, balance, current


def group_by(rows, dimensions) -> list[dict[str, Any]]:
    groups = {}
    for row in rows:
        key = tuple(row[dimension] for dimension in dimensions)
        group = groups.setdefault(key, ZERO.copy())
        for field in VALUES:
            group[field] += row[field]
    return [dict(zip(dimensions, key, strict=True), **values) for key, values in sorted(groups.items())]


def pair_differences(rows, dimensions):
    lookup = defaultdict(dict)
    for row in rows:
        lookup[tuple(row[dimension] for dimension in dimensions)][row["model"]] = row
    return [
        dict(zip(dimensions, key, strict=True), pair=f"{left}-{right}", **{
            field: models.get(left, ZERO)[field] - models.get(right, ZERO)[field] for field in VALUES
        })
        for key, models in sorted(lookup.items()) for left, right in PAIRS
    ]


def concentration(rows, key, unit, total):
    field = f"net_{unit}"
    ranked = sorted(rows, key=lambda row: (-abs(row[field]), row[key]))
    gross = sum(abs(row[field]) for row in ranked)
    removed = [(row[key], total - row[field]) for row in ranked]
    return dict(
        gross_abs=gross,
        top3_abs_share_pct=D(100) * sum(abs(row[field]) for row in ranked[:3]) / gross if gross else None,
        top=[dict(key=row[key], value=row[field], remainder=total - row[field]) for row in ranked[:3]],
        reversed_by=[name for name, value in removed if total * value < 0],
        tied_by=[name for name, value in removed if total != 0 and value == 0],
        all_single_removals_keep_sign=all(total * value > 0 for _, value in removed) if total and ranked else None,
    )


def summarize(accepted, daily, detail, schedule):
    by_security = group_by(detail, ("model", "security_id"))
    by_window = group_by((row for row in daily if row["signal"]), ("model", "signal"))
    for row in by_window:
        signal = row["signal"]
        row["from_exclusive"] = signal
        row["end"] = min(accepted[-1], schedule.last[signal])
        row["complete"] = row["end"] == schedule.last[signal]
    books = []
    for model in BOOKS:
        days = [row for row in daily if row["model"] == model]
        positions = [row for row in detail if row["model"] == model]
        totals = sum_values(days)
        start, end = days[0]["nav_micro"], days[-1]["nav_micro"]
        need(totals["net_micro"] == end - start and abs(totals["net_log_bp"] - log_growth(start, end)) <= LOG_QUANTUM,
             model, "дни не восстанавливают изменение NAV и его логарифм")
        for table in (by_security, by_window):
            reconcile(sum_values([row for row in table if row["model"] == model]), totals, model,
                      "разбивка не восстанавливает итог книги")
        books.append(dict(model=model, start_nav_micro=start, end_nav_micro=end,
                          start_cash_micro=days[0]["cash_before_micro"], simple_bp=D(BP) * (end - start) / start,
                          submissions=sum(row["submitted"] != 0 for row in positions),
                          fills=sum(row["fill"] != 0 for row in positions),
                          refusals=sum(row["submitted"] != 0 and row["fill"] == 0 for row in positions),
                          opens=sum(row["position_change"] == "OPEN" for row in positions),
                          exits=sum(row["position_change"] == "EXIT" for row in positions), **totals))

    pair_days = pair_differences(daily, ("date",))
    pair_securities = pair_differences(by_security, ("security_id",))
    pair_windows = pair_differences(by_window, ("signal", "from_exclusive", "end", "complete"))
    pairs = pair_differences(books, ())
    simple = {row["model"]: row["simple_bp"] for row in books}
    impact = {}
    for row, (left, right) in zip(pairs, PAIRS, strict=True):
        pair = row["pair"]
        row["simple_bp"] = simple[left] - simple[right]
        impact[pair] = {}
        for name, table, key in (("securities", pair_securities, "security_id"), ("sessions", pair_days, "date"),
                                 ("windows", pair_windows, "signal")):
            selected = [item for item in table if item["pair"] == pair and item.get("date") != accepted[0]]
            reconcile(sum_values(selected), row, pair, "попарная разбивка не восстанавливает разность")
            if name != "windows":
                impact[pair][name] = {
                    unit: concentration(selected, key, unit, row[f"net_{unit}"]) for unit in ("micro", "log_bp")
                }
    summary = dict(start=accepted[0], transitions=len(accepted) - 1, books={row["model"]: row for row in books},
                   pairs={row["pair"]: row for row in pairs}, concentration=impact,
                   log_precision=LOG_PRECISION, log_quantum_bp=str(LOG_QUANTUM))
    rows = dict(daily=daily, security_days=detail, securities=by_security, windows=by_window, pairs=pairs,
                pair_days=pair_days, pair_securities=pair_securities, pair_windows=pair_windows, books=books)
    return summary, rows


def json_values(value):
    if isinstance(value, D):
        rounded = value.quantize(LOG_QUANTUM)
        return format(abs(rounded) if rounded == 0 else rounded, "f")
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_values(item) for item in value]
    return value


def analyze(folder: Path, end: str) -> dict:
    """Объяснить только непрерывный общий участок сохраненных закрытий"""
    result = dict(status="OK", end=None, issues=[], summary={}, rows={})
    defects = defaultdict(list)
    try:
        end = iso_day(end, "end")
        schedule = calendar()
        need(schedule.dates[0] <= end <= schedule.dates[-1], "end", "дата за пределами календаря")
        expected = {day for day in schedule.dates if day <= end}
        tables = {name: read_table(Path(folder), name, end, expected, defects) for name in SCHEMAS}
        accepted, daily, detail, previous = [], [], [], {}
        issues = []
        with localcontext() as context:
            context.prec = LOG_PRECISION
            context.rounding = ROUND_HALF_EVEN
            for today in sorted(expected | defects.keys()):
                issues.extend(defects[today])
                for model in BOOKS:
                    if () not in tables["daily"][today][model] and today in expected:
                        issues.append(Defect("UNKNOWN", f"daily/{model}/{today}", "нет закрытия книги"))
                if issues:
                    break
                steps = {}
                for model in BOOKS:
                    day = {name: table[today][model] for name, table in tables.items()}
                    balance, holdings = previous.get(model, (None, {}))
                    try:
                        steps[model] = book_day(model, today, schedule, day, balance, holdings)
                    except Defect as error:
                        issues.append(error)
                if issues:
                    break
                for model, (metrics, contributions, balance, holdings) in steps.items():
                    daily.append(metrics)
                    detail.extend(contributions)
                    previous[model] = balance, holdings
                accepted.append(today)
            if accepted:
                summary, rows = summarize(accepted, daily, detail, schedule)
                summary["requested_end"] = end
                result.update(end=accepted[-1], summary=json_values(summary), rows=json_values(rows))
    except Defect as error:
        issues = [error]
    if issues:
        result.update(status="STOP" if any(item.status == "STOP" for item in issues) else "UNKNOWN",
                      issues=[item.issue for item in issues])
    return result
