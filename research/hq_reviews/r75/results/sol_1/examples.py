"""Вымышленные отметки и независимые снимки счета для R75"""

from fractions import Fraction as F
from typing import Any


KEYS = tuple(f"SYNTHETIC_{n:02d}" for n in range(1, 19))
HELD, NEW = KEYS[:2]
RETURNING, UNUSED = KEYS[-2:]


def make_case(returning=False) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    signal, following = ("2020-02-28", "2020-03-02") if returning else ("2020-01-31", "2020-02-03")
    active = (*KEYS[:15], RETURNING) if returning else KEYS[:16]
    nominal_prices = {HELD: 10_000, NEW: 8_000, RETURNING: 4_000}
    universe, marks, projected = [], [], {}
    for sid in KEYS:
        member = sid in active
        row = dict(signal=signal, security_id=sid, active="1" if member else "0",
                   ordinal=str(active.index(sid) + 1) if member else "")
        universe.append(row)
        nominal = nominal_prices.get(sid, 1_000)
        marks.append(dict(row, signal_at_utc=signal + "T23:00:00+00:00",
                          next_session=following, source_next_session=following,
                          mark_usd=f"{nominal // 100}.{nominal % 100:02d}", nominal_mark_admitted="1",
                          admission="CONDITIONAL", mark_status="conditional_nominal_close",
                          reentered="1" if returning and sid == RETURNING else "0"))
        projected[sid] = {"nominal_cents": nominal, "cents": round(nominal * F(5, 4))}

    account = {
        "model": "H", "date": signal, "cash_micro": 8_600_000_000, "nav_micro": 10_200_000_000,
        "stock": {HELD: 10, RETURNING: 4}, "marks_cents": {HELD: 12_500, RETURNING: 5_000},
        "rights": [
            {"security_id": HELD, "origin": "2020-01-15", "planned": "2020-03-16", "amount_micro": 25_000_000},
            {"security_id": KEYS[2], "origin": "2020-01-15", "planned": "2020-03-16", "amount_micro": 0},
        ],
        "unsettled": [{"security_id": KEYS[3], "origin": signal, "release": following, "amount_micro": 125_000_000}],
    }
    source = dict(op="marks", path="nominal", signal=signal, date=signal, universe=universe, marks=marks)
    mark_unknown(source, projected, UNUSED)
    return source, projected, account


def mark_unknown(source, projected, sid):
    row = next(row for row in source["marks"] if row["security_id"] == sid)
    row.update(mark_usd="", nominal_mark_admitted="0", admission="UNKNOWN", mark_status="SYNTHETIC_GAP")
    projected[sid] = None
