"""Вход R128, исход каждой позиции виден только по окончании месяца"""

import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r127 import feed as previous

FIRST, LAST, END = previous.FIRST, previous.LAST, previous.END
sessions, dates, tape = previous.sessions, previous.dates, previous.tape
NAMES = previous.NAMES
STREAMS = ("panel", "actions", "history", "early", "funds", "nominal")


def usable_at(row, signal, decision_at):
    """Только условное время S02, без суждения о тождестве выпуска"""
    if (
        not decision_at
        or not row.get("available_at_utc")
        or not row.get("label_end_date")
    ):
        return False
    cutoff = datetime.fromisoformat(decision_at)
    stamp = datetime.fromisoformat(row["available_at_utc"])
    if (
        cutoff.utcoffset() is None
        or stamp.utcoffset() is None
        or cutoff.date().isoformat() != signal
    ):
        raise ValueError("Нужно время решения и публикации с часовым поясом")
    return row["label_end_date"] < signal <= LAST and stamp <= cutoff


def pack(root, name, days):
    pins = {
        f: d
        for d, f in (
            line.split() for line in (HERE / "local.sha256").read_text().splitlines()
        )
    }
    key = name + ".csv"
    if sha256((root / key).read_bytes()).hexdigest() != pins[key]:
        raise ValueError("Поврежден индекс " + key)
    yield from tape.blocks(name, days, root)


def frames(asof, root, *, include=(), first="1990-01-31"):
    days = dates(asof)
    if (
        first not in days
        or len(set(include)) != len(include)
        or not set(include) <= set(STREAMS)
    ):
        raise ValueError("Проверьте границы и состав запроса R128")
    days = days[days.index(first) :]
    root = Path(root)
    new = {k: pack(root, k, days) for k in ("panel", "actions") if k in include}
    inherited = tuple(k for k in include if k not in new)
    for f in previous.frames(
        asof, root.parent / "r127", include=inherited, first=first
    ):
        for k, it in new.items():
            block = next(it)
            if block["day"] != f["day"]:
                raise ValueError("Сдвиг месяца " + k)
            if k == "panel":
                f["decision_at"] = block["decision_at"]
            f[k] = block["rows"]
        yield f
