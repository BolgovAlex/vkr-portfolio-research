"""Посессионное чтение срезов S03 и отдельного ретроспективного реестра"""

import csv
import gzip
import json
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SHARED = ROOT / "shared"
FIELDS = (
    "momentum_21",
    "momentum_63",
    "momentum_126",
    "momentum_252",
    "volatility_21_annualized",
    "volatility_63_annualized",
    "drawdown_252",
    "rsi_14",
    "relative_volume_20",
    "parkinson_21_annualized",
    "atr_14_pct",
)
PRIORITY = ("early", "verified", "yahoo")


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def dates(asof):
    return [r["day"] for r in read(SHARED / "dates.csv") if r["day"] <= asof]


def blocks(name, days, root=SHARED):
    """Индекс содержит только даты, адреса и контрольные суммы блоков"""
    idx = {r["day"]: r for r in read(root / (name + ".csv"))}
    with (root / (name + ".gz")).open("rb", buffering=0) as src:
        for day in days:
            r = idx[day]
            src.seek(int(r["start"]))
            raw = src.read(int(r["size"]))
            if sha256(raw).hexdigest() != r["digest"]:
                raise ValueError(f"{name} {day} - повреждение блока")
            x = json.loads(gzip.decompress(raw))
            if x["day"] != day:
                raise ValueError("Нарушена дата блока")
            yield x


def months(days, root=SHARED):
    for x in blocks("market", days, root):
        day = x["day"]
        base = [
            {
                "day": day,
                "ticker": t,
                "observed": obs,
                "values": dict(zip(FIELDS, v, strict=True)),
            }
            for t, obs, v in x["base"]
        ]
        extra = [
            {
                "day": day,
                "ticker": t,
                "source": name,
                "id": label,
                "ok64": a,
                "ok253": b,
                "values": dict(zip(FIELDS, v, strict=True)),
            }
            for t, name, label, a, b, v in x["extra"]
        ]
        yield day, base, extra


def event_rows(days, root=SHARED):
    return [r for x in blocks("events", days, root) for r in x["rows"]]
