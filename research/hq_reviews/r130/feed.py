"""R130. Сигнал, прошлые пары и отдельные последующие сведения"""

import sys
from collections import Counter, deque
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r129 import feed as previous

FIRST, LAST, END = previous.FIRST, previous.LAST, previous.END
DAYS, CALENDAR = previous.DAYS, previous.CALENDAR
sessions = previous.sessions
FIELDS = previous.FIELDS
eligible = previous.eligible
MONTHS = tuple(d for d in previous.previous.dates(LAST) if d >= "1991-11-29")
BFIELDS = (
    "momentum_21",
    "volatility_21_annualized",
    "relative_volume_20",
    "atr_14_pct",
)


def signals(root, *, first=FIRST, through=LAST):
    yield from previous.signals(
        Path(root).parent / "r129", first=first, through=through
    )


def outcomes(root, *, first=CALENDAR[1], through=END):
    yield from previous.outcomes(
        Path(root).parent / "r129", first=first, through=through
    )


def accounts(root, *, first=CALENDAR[1], through=END):
    yield from previous.accounts(
        Path(root).parent / "r129", first=first, through=through
    )


def dates_for(day):
    if day not in DAYS:
        raise ValueError(day)
    i = MONTHS.index(day)
    ends = MONTHS[i - 60 : i]
    if len(ends) != 60 or ends[0] == MONTHS[0]:
        raise ValueError("Неполное окно")
    return ends


def windows(root, *, first=FIRST, through=LAST):
    """Только текущий сигнал и 60 уже закрытых пар на каждую дату"""
    active = previous.selected(DAYS, first, through)
    dates = previous.selected(MONTHS, dates_for(first)[0], dates_for(through)[-1])
    root = Path(root)
    pins = {
        f: d
        for d, f in (
            r.split() for r in (HERE / "local.sha256").read_text().splitlines()
        )
    }
    if sha256((root / "past.csv").read_bytes()).hexdigest() != pins["past.csv"]:
        raise ValueError("Индекс предыстории")
    pairs = previous.previous.tape.blocks("past", dates, root)
    history = deque(maxlen=60)
    for day, signal in zip(
        active, signals(root, first=first, through=through), strict=True
    ):
        expected = dates_for(day)
        for end in expected if not history else expected[-1:]:
            f = next(pairs)
            if (
                f["day"] != end
                or f["start"] != MONTHS[MONTHS.index(end) - 1]
                or end >= day
            ):
                raise ValueError("Сдвиг пары")
            history.append(f)
        if signal["day"] != day or tuple(x["day"] for x in history) != expected:
            raise ValueError("Сдвиг решения")
        yield signal, tuple(history)


def candidates(signal, *, cusip=False):
    items = signal["members"]
    counts = Counter(r["cusip"] for r in items.values() if r["cusip"])
    names = [
        k
        for k, r in items.items()
        if eligible(r, 11)
        and r["values"]["volatility_21_annualized"] > 0
        and r["values"]["volatility_63_annualized"] > 0
        and (not cusip or (r["cusip"] is not None and counts[r["cusip"]] == 1))
    ]
    return tuple(
        sorted(names, key=lambda k: (items[k]["values"]["volatility_63_annualized"], k))
    )


def select(signal, mode):
    if mode == "CORE":
        return tuple(sorted(k for k, r in signal["members"].items() if eligible(r)))
    if mode not in ("V16", "C16"):
        raise ValueError(mode)
    return candidates(signal, cusip=mode == "C16")[:16]


def shares(signal, keys):
    keys = tuple(keys)
    chosen = set(keys)
    if len(chosen) != len(keys) or not chosen <= signal["members"].keys():
        raise ValueError("Проверить ключи")
    weight = min(Fraction(1, 10), Fraction(4, 5 * len(keys))) if keys else Fraction()
    return {k: weight if k in chosen else Fraction() for k in signal["members"]}


SAMPLES = ("BASE", "EARLY", "ANY")


def usable(pair, row, sample):
    """Только признак наличия численного изменения, без сшивки величин"""
    if sample == "ANY":
        return row["any_known"]
    if sample not in SAMPLES:
        raise ValueError(sample)
    field = (
        "early_s03" if sample == "EARLY" and pair["day"] < "1995-02-01" else "snapshot"
    )
    return row[field] is not None
