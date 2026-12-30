"""Единая условная цена одной действующей акции на сессию"""

import csv
import gzip
from decimal import Decimal
from itertools import groupby


def records(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream, strict=True)


def key(row):
    return row["date"], int(row["issue"])


def numbers(raw):
    if not raw:
        return set()
    values = set(raw.split("|"))
    if any(not x or not Decimal(x).is_finite() or Decimal(x) <= 0 for x in values):
        raise ValueError("STOP цена")
    return values


def decide(rows, source):
    """Результат main или cta_first относится к одной акции, не всему старому остатку"""
    if (
        len(rows) not in (1, 2)
        or len({key(r) for r in rows}) != 1
        or len({r["signal"] for r in rows}) != len(rows)
    ):
        raise ValueError("STOP ключи")
    if source and key(source) != key(rows[0]):
        raise ValueError("STOP чужой источник")
    if any(
        r["signal"] >= r["date"]
        or r["quote"] not in ("OK", "BAR", "BASIS")
        or (r["quote"] == "OK") != bool(r["old"])
        for r in rows
    ):
        raise ValueError("STOP время или статус")
    old = {r["old"] for r in rows if r["old"]}
    if any("|" in x or not numbers(x) for x in old):
        raise ValueError("STOP поле старой оценки")
    cta = numbers(source.get("cta"))
    aux = numbers(source.get("extra")) | numbers(source.get("anchor"))
    direct = next(iter(cta)) if len(cta) == 1 else ""
    if len(cta) > 1:
        price, reason = "", "CTA_CONFLICT"
    elif len(old) > 1:
        price, reason = (direct, "CTA_OVERLAP") if direct else ("", "PATH_CONFLICT")
    elif old:
        original = next(iter(old))
        price, reason = (
            ("", "CTA_VS_PATH") if direct and direct != original else (original, "PATH")
        )
    elif direct:
        price, reason = direct, "CTA_GAP"
    elif len(aux) == 1:
        price, reason = next(iter(aux)), "VALUATION"
    elif aux:
        price, reason = "", "AUX_CONFLICT"
    else:
        price, reason = "", "NO_MARK"
    return {
        "main": price,
        "cta_first": direct or price,
        "reason": reason,
        "aux_disagrees": int(len(aux | old | cta) > 1 and bool(aux)),
    }


def sessions(folder):
    """Объединять внутри одной сессии, не использовать цену следующей даты"""
    sources = {}
    for s in records(folder / "sources.csv.gz"):
        k = key(s)
        if k in sources:
            raise ValueError("STOP повтор источника")
        sources[k] = s
    prev = None
    for k, batch in groupby(records(folder / "paths.csv.gz"), key):
        if prev is not None and k <= prev:
            raise ValueError("STOP порядок сессий")
        rows = list(batch)
        source = sources.pop(k, {})
        yield rows, source, decide(rows, source)
        prev = k
    if sources:
        raise ValueError("STOP лишние источники")
