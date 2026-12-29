"""Датированный состав по версии, уже доступной к сигналу."""

from datetime import UTC, date, datetime

US_EXCHANGES = ("NYSE", "AMEX", "NASDAQ")


def iso_day(value):
    if not isinstance(value, str):
        raise ValueError(f"ожидается YYYY-MM-DD: {value!r}")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"ожидается YYYY-MM-DD: {value!r}")
    return parsed


def utc_timestamp(value):
    if not isinstance(value, str):
        raise ValueError(f"ожидается временная метка: {value!r}")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError(f"нужен явный часовой пояс: {value!r}")
    return parsed.astimezone(UTC)


def required_text(row, field):
    value = row.get(field)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"некорректное поле {field}: {value!r}")
    return value


def available_cap(row, signal_day, cutoff_time):
    available = row.get("market_cap_available_at_utc")
    if available is None:
        if row.get("market_cap_cents") is not None or row.get("market_cap_date") is not None:
            raise ValueError("у капитализации отсутствует время доступности")
        return None, None
    available_time = utc_timestamp(available)
    if available_time >= cutoff_time:
        return None, None
    cap_date = iso_day(required_text(row, "market_cap_date"))
    cents = row.get("market_cap_cents")
    if type(cents) is not int or cents <= 0 or cap_date > available_time.date():
        raise ValueError("некорректная капитализация или дата ее оценки")
    if cap_date > signal_day:
        return None, None
    return cents, cap_date.isoformat()


def as_of_universe(records, signal_date, cutoff_at_utc):
    """Вернуть наблюдаемые выпуски. Некорректный доступный срез вызывает ValueError."""
    day = iso_day(signal_date)
    cutoff = utc_timestamp(cutoff_at_utc)
    if cutoff.date() < day:
        raise ValueError("отсечка раньше даты сигнала")

    latest = {}
    seen_versions = set()
    interval_issues = {}
    for row in records:
        available = utc_timestamp(required_text(row, "available_at_utc"))
        if available >= cutoff:
            continue
        interval_id = required_text(row, "interval_id")
        issue = required_text(row, "security_id")
        key = interval_id, available
        if key in seen_versions:
            raise ValueError(f"дубликат версии интервала {interval_id}")
        seen_versions.add(key)
        if interval_issues.setdefault(interval_id, issue) != issue:
            raise ValueError(f"смена ключа выпуска у интервала {interval_id}")
        if interval_id not in latest or available > latest[interval_id][0]:
            latest[interval_id] = available, row

    issues = set()
    aliases = set()
    members = []
    for interval_id, (_, row) in latest.items():
        start = iso_day(required_text(row, "valid_from"))
        if "valid_to" not in row:
            raise ValueError(f"нет поля конца интервала {interval_id}")
        end_value = row["valid_to"]
        end = iso_day(end_value) if end_value is not None else None
        if end is not None and end <= start:
            raise ValueError(f"пустой или обратный интервал {interval_id}")
        if day < start or (end is not None and day >= end):
            continue
        security_id = row["security_id"]
        exchange = required_text(row, "exchange")
        ticker = required_text(row, "ticker")
        alias = exchange, ticker
        if security_id in issues or alias in aliases:
            raise ValueError(f"пересечение интервалов выпуска или тикера {security_id}")
        issues.add(security_id)
        aliases.add(alias)
        country = required_text(row, "country")
        share_class = required_text(row, "share_class")
        issuer_id = required_text(row, "issuer_id")
        if country != "US" or share_class != "COMMON" or exchange not in US_EXCHANGES:
            continue
        cents, cap_date = available_cap(row, day, cutoff)
        members.append({
            "security_id": security_id,
            "issuer_id": issuer_id,
            "exchange": exchange,
            "ticker": ticker,
            "market_cap_cents": cents,
            "market_cap_date": cap_date,
        })

    members.sort(key=lambda member: member["security_id"])
    return {
        "signal_date": signal_date,
        "cutoff_at_utc": cutoff.isoformat(),
        "members": members,
        "known_issues": len(members),
        "known_issuers": len({row["issuer_id"] for row in members}),
        "known_capitalizations": sum(row["market_cap_cents"] is not None for row in members),
        "known_by_exchange": {
            exchange: sum(member["exchange"] == exchange for member in members)
            for exchange in US_EXCHANGES
        },
        "market_denominator_status": "UNKNOWN",
    }


def example_records():
    """Вымышленные версии для проверки причинной отсечки."""

    def record(number, ticker, exchange, *, start="2020-01-02", end=None,
               version="2020-01-02T18:00:00Z", interval="a", cap: int | None = 10_000_000,
               cap_day: str | None = "2020-01-02", cap_time: str | None = "2020-01-02T18:00:00Z",
               share_class="COMMON", issuer=None):
        return {
            "interval_id": f"TEST.{number:03d}-{interval}",
            "security_id": f"TEST.{number:03d}",
            "issuer_id": f"CO.{issuer if issuer is not None else number:03d}",
            "exchange": exchange, "ticker": ticker, "country": "US",
            "share_class": share_class, "valid_from": start, "valid_to": end,
            "available_at_utc": version, "market_cap_cents": cap,
            "market_cap_date": cap_day, "market_cap_available_at_utc": cap_time,
        }

    return [
        record(1, "ALPHA", "NYSE"),
        record(1, "ALPHA", "NYSE", end="2020-02-03", version="2020-01-31T18:00:00Z"),
        record(1, "ALFA", "NYSE", start="2020-02-03", interval="b",
               version="2020-01-31T18:00:00Z", cap=16_000_000, cap_day="2020-02-03",
               cap_time="2020-02-03T22:00:00Z"),
        record(2, "REUSE", "AMEX"),
        record(2, "REUSE", "AMEX", end="2020-03-02", version="2020-03-05T20:00:00Z"),
        record(3, "REUSE", "AMEX", start="2020-03-09", version="2020-03-06T18:00:00Z",
               cap_day="2020-03-09", cap_time="2020-03-09T20:00:00Z"),
        record(4, "NEW", "NASDAQ", start="2020-03-16", version="2020-03-16T21:00:00Z",
               cap_day="2020-03-16", cap_time="2020-03-16T21:00:00Z"),
        record(5, "TWIN", "NASDAQ", issuer=1, cap=None, cap_day=None, cap_time=None),
        record(6, "FUND", "NYSE", share_class="ETF"),
    ]


def registry_examples():
    records = example_records()
    cases = (
        ("january", "2020-01-31", "22:00:00"),
        ("available_rename_cap_pending", "2020-02-03", "21:59:59"),
        ("capitalization_equal_cutoff", "2020-02-03", "22:00:00"),
        ("capitalization_available", "2020-02-03", "22:00:01"),
        ("exit_report_pending", "2020-03-02", "22:00:00"),
        ("exit_report_available", "2020-03-05", "22:00:00"),
        ("ticker_reassigned", "2020-03-09", "21:00:00"),
        ("listing_equal_cutoff", "2020-03-16", "21:00:00"),
        ("listing_available", "2020-03-16", "21:00:01"),
        ("final", "2020-03-31", "21:00:00"),
    )
    snapshots = [
        (case, as_of_universe(records, day, f"{day}T{time}Z"))
        for case, day, time in cases
    ]
    first = {row["security_id"] for row in snapshots[0][1]["members"]}
    final = {row["security_id"] for row in snapshots[-1][1]["members"]}
    retained = first & final
    return snapshots, {
        "initial_issues": sorted(first),
        "final_issues": sorted(final),
        "survivor_filtered_initial_issues": sorted(retained),
        "incorrectly_removed": sorted(first - final),
        "incorrectly_backfilled_if_using_final_list": sorted(final - first),
    }
