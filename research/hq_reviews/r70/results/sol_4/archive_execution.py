"""Связь архивной заявки и исполнения без восстановления отсутствующих строк"""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction


BP = 10_000
FEE_BP = 3
POLICIES = {
    "H": ("kelly", "history", "standard"),
    "B": ("kelly", "boosted_market", "standard"),
    "M": ("markowitz", "history", "standard"),
}


def book_key(row):
    model = row["model"]
    if model not in POLICIES:
        raise ValueError(f"Неизвестная политика {model}")
    return int(row["year"]), model


def read_calendars(daily):
    snapshots = defaultdict(dict)
    for row in daily:
        key = book_key(row)
        day = row["date"]
        if date.fromisoformat(day).isoformat() != day or day in snapshots[key]:
            raise ValueError(f"Повтор или неверная дата счета {key}/{day}")
        snapshots[key][day] = Fraction(row["nav_usd"])
    calendars = {key: tuple(sorted(rows)) for key, rows in snapshots.items()}
    for (year, model), days in calendars.items():
        if len(days) < 2 or calendars.get((year, "H")) != days:
            raise ValueError(f"Несопоставимый календарь {year}/{model}")
    initial = {key: snapshots[key][days[0]] for key, days in calendars.items()}
    if any(nav <= 0 for nav in initial.values()):
        raise ValueError("Начальный капитал должен быть положительным")
    return calendars, initial


def read_packets(packet_rows, calendars):
    following = {(*key, prior): current for key, days in calendars.items()
                 for prior, current in zip(days, days[1:])}
    packets = {}
    for row in packet_rows:
        key = (*book_key(row), row["date"])
        lines = int(row["lines"])
        if key in packets or key not in following or lines < 0:
            raise ValueError(f"Неверный ключ пакета {key}")
        packets[key] = (following[key], lines)
    return packets


def read_fills(fills):
    indexed = {}
    context_books = defaultdict(dict)
    for row in fills:
        year, model = book_key(row)
        day, issue = row["date"], row["security_id"]
        key = (year, model, day, issue)
        size, price, fee = int(row["field_3"]), Fraction(row["field_4"]), Fraction(row["field_5"])
        if key in indexed or not issue or size == 0 or price <= 0:
            raise ValueError(f"Неверная или повторная строка исполнения {key}")
        if fee != Fraction(FEE_BP, BP) * abs(size) * price:
            raise ValueError(f"Комиссия расходится с 3 б.п. {key}")
        indexed[key] = (size, price, fee)
        context_books[year, day, issue][model] = price
    return indexed, context_books


def join_orders(orders, packets, fills, context_books):
    counts = Counter()
    seen = set()
    used_fills = set()
    execution = []
    for order in orders:
        year, model = book_key(order)
        signal, issue = order["date"], order["security_id"]
        package = (year, model, signal)
        if package not in packets or not issue:
            raise ValueError(f"Нет пакета для заявки {package}/{issue}")
        day, _ = packets[package]
        key = (year, model, day, issue)
        sent = int(order["field_2"])
        limit = Fraction(order["field_3"])
        if key in seen or sent == 0 or limit <= 0:
            raise ValueError(f"Неверная или повторная заявка {key}")
        seen.add(key)
        counts[package] += 1
        direction = 1 if sent > 0 else -1
        actual = fills.get(key)
        rank = int(order["ordinal"])
        context = context_books.get((year, day, issue), {}) if actual is None else {}
        sources = "|".join(sorted(context))

        filled = price = margin = nominal = fee = None
        if actual is not None:
            filled, price, fee = actual
            margin = direction * (limit - price) / price
            if filled != sent or margin < 0:
                raise ValueError(f"Архивное исполнение расходится с заявкой {key}")
            nominal = abs(filled) * price
            used_fills.add(key)

        if actual is not None:
            reference = "OWN_MODEL_EXECUTION_PRICE"
        elif not context:
            reference = "NO_PRICE_REFERENCE"
        elif len(set(context.values())) == 1:
            reference = "OTHER_BOOK_CONTEXT_ONLY"
        else:
            reference = "CONFLICTING_OTHER_BOOK_CONTEXT"

        execution.append({
            "year": year,
            "model": model,
            "signal": signal,
            "execution": day,
            "security_id": issue,
            "side": "BUY" if sent > 0 else "SELL",
            "ordinal": rank,
            "sent": sent,
            "filled": filled,
            "limit_usd": limit,
            "model_price_usd": price,
            "headroom_ratio": margin,
            "headroom_bp": None if margin is None else margin * BP,
            "nominal_usd": nominal,
            "fee_usd": fee,
            "outcome": "FILLED" if actual is not None else "UNKNOWN",
            "fill_record": "PRESENT" if actual is not None else "ABSENT",
            "reference_status": reference,
            "other_book_context": sources,
            "nonexecution_reason": "NOT_APPLICABLE" if actual is not None else "UNKNOWN",
            "market_outcome": "UNKNOWN",
        })

    if used_fills != set(fills):
        raise ValueError("Для архивной строки исполнения нет исходной заявки")
    for package, (_, expected) in packets.items():
        if counts[package] != expected:
            raise ValueError(f"Число строк расходится с пакетом {package}")
    return sorted(execution, key=lambda row: (row["year"], row["model"], row["execution"], row["ordinal"]))


def check_books(execution, packets, calendars, books, fields):
    checks = {}
    for row in fields:
        key = book_key(row)
        if key in checks:
            raise ValueError(f"Повтор строки проверки {key}")
        checks[key] = row
    seen = set()
    counts = Counter()
    filled = Counter()
    notional = Counter()
    fees = Counter()
    for row in execution:
        key = row["year"], row["model"]
        counts[key] += 1
        if row["filled"] is not None:
            filled[key] += 1
            notional[key] += row["nominal_usd"]
            fees[key] += row["fee_usd"]
    packet_counts = Counter((year, model) for year, model, _ in packets)

    for row in books:
        key = book_key(row)
        if key in seen or key not in checks or key not in calendars:
            raise ValueError(f"Неполная или повторная сводка книги {key}")
        policy = tuple(row[name] for name in ("method", "forecast", "order_policy"))
        if policy != POLICIES[row["model"]]:
            raise ValueError(f"Изменилась политика книги {key}")
        panel = checks[key]
        days = calendars[key]
        observed = (
            days[0], days[-1], len(days), packet_counts[key], counts[key], filled[key],
            counts[key] - filled[key], row["status"],
        )
        expected = (
            panel["first"], panel["last"], int(panel["dates"]), int(panel["signals"]),
            int(panel["orders"]), int(panel["fills"]), int(panel["unmatched"]), panel["source_status"],
        )
        if observed != expected or panel["paired_fields"] != "MATCH":
            raise ValueError(f"Ключи книги расходятся с описью {key}")
        if (notional[key], fees[key]) != (Fraction(row["accounting_traded_notional_usd"]),
                                        Fraction(row["accounting_fees_usd"])):
            raise ValueError(f"Номинал или комиссия расходятся с архивным учетом {key}")
        seen.add(key)
    if seen != set(calendars) or seen != set(checks):
        raise ValueError("Неполный набор архивных книг")


def prepare_archive(orders, fills, packets, daily, books, fields):
    """Возвращает архивные строки и собственные календари стартов"""
    calendars, initial = read_calendars(daily)
    packages = read_packets(packets, calendars)
    recorded_fills, context_books = read_fills(fills)
    execution = join_orders(orders, packages, recorded_fills, context_books)
    check_books(execution, packages, calendars, books, fields)
    return execution, calendars, initial
