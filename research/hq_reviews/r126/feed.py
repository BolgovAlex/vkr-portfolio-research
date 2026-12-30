"""Общий вход R126, без загрузки блоков после запрошенного закрытия"""

import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r124 import tape

FIRST = "1996-12-31"
LAST = "2021-11-30"
END = "2021-12-31"
FUNDS = ("security_id", "ticker", "provider_ticker", "first_session", "count")
EARLY = ("ticker", "permno", "source", "symbol", "first_session", "agrees", "count")
FIELDS = {"funds": FUNDS, "early": EARLY, "prices": (*EARLY, "bars")}


def dates(asof=END):
    days = tape.dates(asof)
    if not days or days[-1] != asof or asof > END:
        raise ValueError("Нужно закрытие месяца из R124")
    return days


def sessions(asof=END):
    return [
        r["day"] for r in tape.read(HERE / "shared/sessions.csv") if r["day"] <= asof
    ]


def local_rows(name, days, root):
    fields = FIELDS[name]
    pins = {
        line.split()[1]: line.split()[0]
        for line in (HERE / "local.sha256").read_text().splitlines()
    }
    index = name + ".csv"
    if sha256((root / index).read_bytes()).hexdigest() != pins[index]:
        raise ValueError("Поврежден индекс " + name)
    for block in tape.blocks(name, days, root):
        yield [dict(zip(fields, row, strict=True)) for row in block["rows"]]


def frames(asof, root, *, include=(), first="1990-01-31"):
    """Ровно по одному срезу на закрытие из [first, asof]"""
    days = dates(asof)
    if (
        first not in days
        or len(set(include)) != len(include)
        or not set(include) <= FIELDS.keys()
    ):
        raise ValueError("Начало окна или набор данных")
    days = days[days.index(first) :]
    extra = {name: local_rows(name, days, Path(root)) for name in include}
    for (day, base, addons), events in zip(
        tape.months(days), tape.blocks("events", days), strict=True
    ):
        if events["day"] != day:
            raise ValueError("Дата событий")
        yield {
            "day": day,
            "base": base,
            "extra": addons,
            "events": events["rows"],
            **{name: next(it) for name, it in extra.items()},
        }
