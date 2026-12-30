"""Срезы для R127. История, оценки и номинал в разных полях"""

import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r124 import tape
from r126 import feed as previous

FIRST = previous.FIRST
LAST = previous.LAST
END = previous.END
sessions = previous.sessions
dates = previous.dates
NAMES = ("snapshot", "s03", "yahoo_long", "fnspid", "kibot", "yahoo")
FIELDS = {
    "adjusted": ("security_id", "ticker", "provider_ticker", "bars"),
    "nominal": (
        "anchor",
        "security_id",
        "date",
        "kind",
        "price",
        "quote",
        "event",
        "factor",
        "basis_failure",
        "cash_failure",
    ),
    "history": (
        "ticker",
        "start",
        "end",
        "crossing",
        "end_status",
        "start_seen",
        "provider_left",
        "provider_right",
        "estimates",
    ),
}


def available(cutoff, received, version):
    """Ограничение строгого среза для отдельного поля с двумя подтвержденными временами"""
    if any(x is None for x in (cutoff, received, version)):
        return False
    for x in (cutoff, received, version):
        if not isinstance(x, datetime) or x.utcoffset() is None:
            raise ValueError("Нужны отметки времени с часовым поясом")
    return max(received, version) <= cutoff


STREAMS = (*FIELDS, "funds", "early")


def pack(name, days, root):
    key = name + ".csv"
    pins = {
        row.split()[1]: row.split()[0]
        for row in (HERE / "local.sha256").read_text().splitlines()
    }
    if sha256((root / key).read_bytes()).hexdigest() != pins[key]:
        raise ValueError("Поврежден индекс " + key)
    for block in tape.blocks(name, days, root):
        yield [dict(zip(FIELDS[name], row, strict=True)) for row in block["rows"]]


def frames(asof, root, *, include=(), first="1990-01-31"):
    """Ровно один срез на закрытие каждого месяца. Дата включительно"""
    days = dates(asof)
    if (
        first not in days
        or len(set(include)) != len(include)
        or not set(include) <= set(STREAMS)
    ):
        raise ValueError("Проверьте границы и состав запроса R127")
    root = Path(root)
    indices = days.index(first)
    extra = {
        name: pack(name, days[indices:], root) for name in include if name in FIELDS
    }
    inherited = tuple(k for k in ("funds", "early") if k in include)
    calendar = sessions(asof)
    pos = {d: i for i, d in enumerate(calendar)}
    for index, f in enumerate(
        previous.frames(asof, root.parent / "r126", include=inherited, first=first),
        start=indices,
    ):
        d = f["day"]
        start = days[index - 1] if index else None
        span = calendar[pos[start] : pos[d] + 1] if start else []
        yield {
            **f,
            "start": start,
            "span": span,
            **{name: next(it) for name, it in extra.items()},
        }
