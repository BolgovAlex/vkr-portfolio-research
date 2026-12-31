"""R129. Три независимых запроса к локальной проекции истории США"""

import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r128 import feed as previous

FIRST, LAST, END = previous.FIRST, previous.LAST, previous.END
FIELDS = previous.tape.FIELDS
VERSIONS = (*previous.NAMES, "s02")
sessions = previous.sessions
CALENDAR = tuple(d for d in previous.dates() if d >= FIRST)
DAYS = CALENDAR[:-1]


def blocks(name, days, root):
    pins = {
        f: d
        for d, f in (
            line.split() for line in (HERE / "local.sha256").read_text().splitlines()
        )
    }
    key = name + ".csv"
    root = Path(root)
    if sha256((root / key).read_bytes()).hexdigest() != pins[key]:
        raise ValueError("Поврежден индекс " + key)
    yield from previous.tape.blocks(name, days, root)


def selected(domain, first, through):
    if first not in domain or through not in domain or first > through:
        raise ValueError("Ожидается непустой диапазон закрытий")
    return domain[domain.index(first) : domain.index(through) + 1]


def signals(root, *, first=FIRST, through=LAST):
    """Только сведения на заданные даты решения"""
    yield from blocks("signals", selected(DAYS, first, through), root)


def outcomes(root, *, first=CALENDAR[1], through=END):
    """Только последующие изменения. Обе границы заданы по дате окончания"""
    for block in blocks("outcomes", selected(CALENDAR[1:], first, through), root):
        if block["start"] != DAYS[CALENDAR.index(block["day"]) - 1]:
            raise ValueError("Сдвиг начала месяца")
        yield block


def accounts(root, *, first=CALENDAR[1], through=END):
    """Номинальные записи и действия S04 не позднее правого края через R128"""
    selected(CALENDAR[1:], first, through)
    for f in previous.frames(
        through, Path(root).parent / "r128", first=first, include=("nominal", "actions")
    ):
        yield {key: f[key] for key in ("start", "day", "span", "nominal", "actions")}


def eligible(member, n=8):
    if n not in (8, 11):
        raise ValueError("8 или 11 полей")
    return (member["permno"] is not None or member["cusip"] is not None) and all(
        member["values"][k] is not None for k in FIELDS[:n]
    )
