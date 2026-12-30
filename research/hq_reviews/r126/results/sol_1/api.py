"""Датированные кандидаты по двум независимым пространствам ключей"""

from collections import Counter, defaultdict
from datetime import date

NAMESPACES = ("permno", "cusip")


def _literal(value):
    return isinstance(value, str) and bool(value.strip())


def _day(value):
    if not isinstance(value, str):
        raise ValueError("Нужна дата YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Нужна дата YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError("Нужна дата YYYY-MM-DD")
    return value


def _rows(frame, source):
    rows = frame.get(source)
    if not isinstance(rows, list):
        raise ValueError(f"{source}: нужен список строк")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{source}: повреждена строка")
        ticker = row.get("ticker")
        if not _literal(ticker):
            raise ValueError(f"{source}: недопустимая архивная метка")
        expected_day = frame["day"]
        row_day = row.get("day", expected_day) if source == "funds" else row.get("day")
        if row_day != expected_day:
            raise ValueError(f"{source}: строка принадлежит другой дате среза")
        yield ticker, row


def _candidates(frame, source, field):
    candidates = defaultdict(set)
    owners = defaultdict(set)
    occurrences = Counter()
    for ticker, row in _rows(frame, source):
        identifier = row.get(field)
        if not _literal(identifier):
            raise ValueError(f"{source}: недопустимый ключ {field}")
        if source == "funds" and row.get("first_session") is not None:
            if _day(row["first_session"]) > frame["day"]:
                raise ValueError("funds: начало окна позже даты среза")
        candidates[ticker].add(identifier)
        owners[identifier].add(ticker)
        occurrences[ticker] += 1
    return candidates, owners, occurrences


def _select(ticker, source, single_row=False):
    candidates, owners, occurrences = source
    identifiers = candidates.get(ticker)
    if not identifiers:
        return None, "NO_SOURCE"
    reasons = []
    if len(identifiers) != 1 or (single_row and occurrences[ticker] != 1):
        reasons.append("AMBIGUOUS")
    if any(len(owners[identifier]) > 1 for identifier in identifiers):
        reasons.append("SHARED_ID")
    if reasons:
        return None, "+".join(reasons)
    return next(iter(identifiers)), "UNIQUE"


def identify(frame) -> dict:
    """Вернуть по каждой метке base два отдельных кандидата и причины"""
    if not isinstance(frame, dict):
        raise ValueError("frame должен быть словарем")
    _day(frame.get("day"))
    members = set()
    for ticker, _ in _rows(frame, "base"):
        if ticker in members:
            raise ValueError("base: повтор архивной метки в срезе")
        members.add(ticker)

    extra = _candidates(frame, "extra", "id")
    funds = _candidates(frame, "funds", "security_id")
    identified = {}
    for ticker in sorted(members):
        permno, permno_reason = _select(ticker, extra)
        cusip, cusip_reason = _select(ticker, funds, single_row=True)
        identified[ticker] = {
            "permno": permno,
            "cusip": cusip,
            "status": "OK" if permno is not None or cusip is not None else "UNKNOWN",
            "reason": f"PERMNO:{permno_reason}|CUSIP:{cusip_reason}",
        }
    return identified


def lookup(identified, namespace, identifier) -> str | None:
    """Найти единственную метку по известному ключу в результате одного дня"""
    if namespace not in NAMESPACES or not _literal(identifier):
        raise ValueError("Нужен непустой ключ в пространстве permno или cusip")
    matches = [ticker for ticker, row in identified.items() if row[namespace] == identifier]
    return matches[0] if len(matches) == 1 else None
