"""Пригодность входов одного среза индекса, без данных о следующем месяце"""

from collections import Counter, defaultdict
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


# Модуль должен работать и при загрузке штабом по имени файла через -I
_spec = spec_from_file_location(
    "_r126_enrich", Path(__file__).resolve().parents[3] / "r124/results/sol_4/api.py"
)
if _spec is None or _spec.loader is None:
    raise ImportError("R126 - недоступен модуль enrich из описи R124")
_r124 = module_from_spec(_spec)
_spec.loader.exec_module(_r124)

FIELDS = _r124.FIELDS
enrich = _r124.enrich


def _day(value, where):
    try:
        if date.fromisoformat(value).isoformat() == value and value <= "2021-12-31":
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{where} - неверная дата")


def _calendar(day, sessions):
    if not sessions or sessions[-1] != day:
        raise ValueError(f"sessions - нужна шкала по {day} включительно")
    previous = ""
    for item in sessions:
        if _day(item, "sessions") <= previous:
            raise ValueError(f"sessions - порядок на {item}")
        previous = item
    return sessions[-253] if len(sessions) >= 253 else None


def _index(rows, name, first, day):
    groups = defaultdict(list)
    for row in rows:
        keys = ("ticker", "permno", "source", "symbol") if name == "early" else (
            "ticker", "security_id", "provider_ticker"
        )
        if not isinstance(row, dict) or any(
            not isinstance(row.get(k), str) or not row[k].strip() for k in keys
        ):
            raise ValueError(f"{name} - ключ на {day}")
        here = f"{name} {day} {row['ticker']}"
        if row.get("day", day) != day:
            raise ValueError(f"{here} - чужая дата")
        start = _day(row.get("first_session"), here)
        if start > day or (first is not None and start != first):
            raise ValueError(f"{here} - начало 253 сессий")
        count = row.get("count")
        if type(count) is not int or not 0 <= count <= 253:
            raise ValueError(f"{here} - count")
        if name == "early":
            if row["source"] not in ("kibot", "yahoo"):
                raise ValueError(f"{here} - source")
            if "agrees" not in row or (row["agrees"] is not None and type(row["agrees"]) is not bool):
                raise ValueError(f"{here} - agrees")
        groups[row["ticker"]].append(row)
    return groups


def _early(rows, ids):
    if not rows:
        return None, "NO_ROW"
    if len(ids) != 1:
        return None, "NO_UNIQUE_PERMNO"
    matched = [r for r in rows if r["permno"] in ids]
    if not matched:
        return None, "PERMNO_MISMATCH"
    sources = Counter(r["source"] for r in matched)
    if any(n != 1 for n in sources.values()):
        raise ValueError(f"early - повтор поставщика для {matched[0]['ticker']}")
    # Оба условия должны выполняться в одной и той же версии
    full = [r for r in matched if r["count"] == 253]
    if not full:
        return False, "SHORT"
    if any(r["agrees"] is True for r in full):
        return True, "OK"
    if any(r["agrees"] is None for r in full):
        return None, "AGREEMENT_UNKNOWN"
    return False, "DISAGREEMENT"


def _fund(rows, occurrences):
    if not rows:
        return None, "NO_ROW"
    if len(rows) != 1:
        return None, "MULTIPLE_TICKER"
    row = rows[0]
    if occurrences[row["security_id"]] != 1:
        return None, "REUSED_SECURITY_ID"
    if row["count"] < 253:
        return False, "SHORT"
    return True, "OK"


def assess(frame, sessions):
    """По каждой метке дать поля R124 и два независимых свидетельства глубины"""
    if not isinstance(frame, dict):
        raise ValueError("frame - нужен словарь")
    day = _day(frame.get("day"), "frame")
    for group in ("base", "extra", "early", "funds"):
        if not isinstance(frame.get(group), list):
            raise ValueError(f"{day} - отсутствует список {group}")
    first = _calendar(day, sessions)
    enriched = enrich(frame["base"], frame["extra"])
    early = _index(frame["early"], "early", first, day)
    funds = _index(frame["funds"], "funds", first, day)
    occurrences = Counter(row["security_id"] for row in frame["funds"])
    permnos = defaultdict(set)
    for row in frame["extra"]:
        if row["id"] is not None:
            if not isinstance(row["id"], str) or not row["id"].strip():
                raise ValueError(f"extra - нужен строковый PERMNO на {day}")
            permnos[row["ticker"]].add(row["id"])

    result = {}
    for row in enriched:
        if row["day"] != day:
            raise ValueError(f"base - чужая дата на {day}")
        ticker = row["ticker"]
        fields = [k for k in FIELDS if row["values"][k] is not None]
        complete = len(fields) == len(FIELDS)
        if first is None:
            e, er = f, fr = None, "SHORT_CALENDAR"
        else:
            e, er = _early(early.get(ticker), permnos[ticker])
            f, fr = _fund(funds.get(ticker), occurrences)
        status = "COMPLETE" if complete else "MISSING_FIELDS"
        result[ticker] = {
            "fields": fields,
            "complete": complete,
            "first_session": first,
            "early253": e,
            "fund253": f,
            "reason": f"{status}|early={er}|fund={fr}",
        }
    return result
