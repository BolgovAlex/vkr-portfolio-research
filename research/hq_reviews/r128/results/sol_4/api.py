"""Датированная оценка S02 по связи выпуска на старте"""

from collections import defaultdict
from datetime import date, datetime, timezone
from math import isfinite

from r126.results.sol_1.api import identify

END = date(2021, 12, 31)
OBSERVED = {"observed_saved_snapshot_proxy", "observed_archive_proxy"}
QUARANTINE = {"admission", "label"}


def _day(value, place):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{place}: нужна дата ISO") from None
    if day.isoformat() != value or day > END:
        raise ValueError(f"{place}: дата вне формата или допуска R128")
    return day


def _pair(previous, current):
    start = _day(previous.get("day"), "previous.day")
    end = _day(current.get("day"), "current.day")
    month_gap = (end.year - start.year) * 12 + end.month - start.month
    if month_gap != 1 or current.get("start") != start.isoformat():
        raise ValueError("current.start: нужны соседние месячные кадры")
    span = current.get("span")
    if not isinstance(span, (list, tuple)) or len(span) < 2:
        raise ValueError("current.span: отсутствует один из краев")
    days = [_day(day, "current.span") for day in span]
    if days[0] != start or days[-1] != end or any(
        left >= right for left, right in zip(days, days[1:])
    ):
        raise ValueError("current.span: неверные края или порядок сессий")
    return start.isoformat(), end.isoformat()


def _rows(frame, field, *, optional=False):
    rows = frame.get(field, [] if optional else None)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{field}: нужен список словарей")
    return rows


def _literal(value, place):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{place}: нужна точная непустая метка")
    return value


def _funds(frame, *, optional=False):
    by_ticker = defaultdict(list)
    by_provider = defaultdict(set)
    keys = set()
    for row in _rows(frame, "funds", optional=optional):
        ticker = _literal(row.get("ticker"), "funds.ticker")
        cusip = _literal(row.get("security_id"), "funds.security_id")
        if _day(row.get("day", frame["day"]), "funds.day").isoformat() != frame["day"]:
            raise ValueError("funds.day: запись другого кадра")
        provider = row.get("provider_ticker")
        if provider is not None:
            _literal(provider, "funds.provider_ticker")
            by_provider[provider].add((ticker, cusip))
        key = ticker, cusip, provider
        if key in keys:
            raise ValueError("funds: повтор первичного ключа")
        keys.add(key)
        by_ticker[ticker].append(key)
    return by_ticker, by_provider


def _panel(current, start, end):
    ending = date.fromisoformat(end)
    rows = {}
    providers = defaultdict(set)
    owners = defaultdict(set)
    for row in _rows(current, "panel"):
        dates = row.get("signal_date"), row.get("label_end_date")
        if dates != (start, end):
            raise ValueError("panel: запись для другой пары signal_date и label_end_date")
        cusip = _literal(row.get("security_id"), "panel.security_id")
        provider = _literal(row.get("provider_ticker"), "panel.provider_ticker")
        key = cusip, provider
        if key in rows:
            raise ValueError("panel: повтор первичного ключа")
        flags = row.get("quarantine")
        if (
            not isinstance(flags, list)
            or any(not isinstance(flag, str) or flag not in QUARANTINE for flag in flags)
            or len(flags) != len(set(flags))
        ):
            raise ValueError("panel.quarantine: неизвестный или повторный флаг")
        clock_failure = _clock_failure(row.get("available_at_utc"), ending)
        rows[key] = row, clock_failure
        providers[cusip].add(provider)
        owners[provider].add(cusip)
    return rows, providers, owners


def _conversions(previous, current, start, end):
    conversions = set()
    for frame in (previous, current):
        for row in _rows(frame, "events", optional=True):
            day = _day(row.get("day"), "events.day").isoformat()
            if day > frame["day"]:
                raise ValueError("events.day: запись позже кадра")
            if start <= day <= end and row.get("kind") == "CONVERSION":
                conversions.add(_literal(row.get("ticker"), "events.ticker"))
    return conversions


def _result(end, reason, *, value=None, stamp=None, flags=()):
    return {
        "value": value,
        "label_end_date": end,
        "available_at_utc": stamp,
        "reason": reason,
        "quarantine_flags": flags,
    }


def _clock_failure(stamp, ending):
    if stamp is None:
        return "NO_OBSERVATION_CLOCK"
    try:
        available = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        raise ValueError("panel.available_at_utc: недопустимое время") from None
    if available.utcoffset() is None:
        raise ValueError("panel.available_at_utc: отсутствует часовой пояс")
    utc_day = available.astimezone(timezone.utc).date()
    if utc_day < ending or utc_day > END:
        return "OBSERVATION_CLOCK_OUTSIDE"
    return None


def _observation(row, end, clock_failure, quarantine):
    status = row.get("status")
    if not isinstance(status, str) or status not in OBSERVED:
        return _result(end, "UNOBSERVED_STATUS")
    if clock_failure:
        return _result(end, clock_failure)
    value = row.get("provider_adjusted_return_proxy")
    if type(value) not in (int, float) or value <= -1:
        return _result(end, "INVALID_PROXY")
    try:
        finite = isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        return _result(end, "INVALID_PROXY")
    flags = tuple(sorted(row["quarantine"]))
    stamp = row["available_at_utc"]
    if quarantine and flags:
        return _result(end, "QUARANTINED", stamp=stamp, flags=flags)
    return _result(end, status, value=value, stamp=stamp, flags=flags)


def proxy(previous, current, *, quarantine=True):
    """Вернуть отдельный месячный результат S02 для каждой исходной метки"""
    start, end = _pair(previous, current)
    links = identify(previous)
    funds, start_owners = _funds(previous)
    end_funds, end_owners = _funds(current, optional=True)
    records, panel_providers, panel_owners = _panel(current, start, end)
    conversions = _conversions(previous, current, start, end)

    results = {}
    for ticker, link in links.items():
        cusip = link["cusip"]
        if cusip is None:
            reason = "START_CUSIP_AMBIGUOUS" if ticker in funds else "NO_START_CUSIP"
            results[ticker] = _result(end, reason)
            continue
        _, _, provider = funds[ticker][0]
        if provider is None or start_owners[provider] != {(ticker, cusip)}:
            reason = "NO_START_PROVIDER" if provider is None else "START_PROVIDER_SHARED"
            results[ticker] = _result(end, reason)
            continue
        if (
            ticker in conversions
            or any(key[1] != cusip for key in end_funds.get(ticker, ()))
            or any(key[1] != cusip for key in end_owners.get(provider, ()))
        ):
            results[ticker] = _result(end, "END_IDENTITY_CONFLICT")
            continue

        providers = panel_providers.get(cusip, set())
        owners = panel_owners.get(provider, set())
        if len(providers) > 1 or len(owners) > 1:
            results[ticker] = _result(end, "PANEL_LINK_AMBIGUOUS")
        elif owners and cusip not in owners:
            results[ticker] = _result(end, "PANEL_CUSIP_MISMATCH")
        elif providers and provider not in providers:
            results[ticker] = _result(end, "PANEL_PROVIDER_MISMATCH")
        elif (cusip, provider) not in records:
            results[ticker] = _result(end, "NO_PANEL_RECORD")
        else:
            row, clock_failure = records[cusip, provider]
            results[ticker] = _observation(row, end, clock_failure, quarantine)
    return results
