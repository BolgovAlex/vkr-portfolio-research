"""R201. Известные на сигнале пределы и пары позднее наблюдаемых агрегатов"""

from pathlib import Path
from fractions import Fraction as Q
import json

HERE = Path(__file__).resolve().parent
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r186/feed.py",
        "r186/shared/cases.csv",
        "r187/feed.py",
        "r187/shared/signals.csv",
    )
)
DELAYS = (0, 100, 1000)
SIZES = (100, 500, 2000, 10000)
PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
FEE = 3
CENTS = 100
DEN = 10000


def require(test, reason, kind="STOP"):
    if not test:
        raise ValueError(f"{kind} {reason}")


def integer(x, minimum=0):
    require(x is not None, "не хватает числа", UNKNOWN)
    require(type(x) is int and x >= minimum, "диапазон целого")
    return x


def terms(side, mid2):
    """mid2 равен удвоенной середине в центах, лимит целый в центах"""
    require(side in ("BUY", "SELL"), "направление")
    d = 1 if side == "BUY" else -1
    bound = Q(integer(mid2, 1) * (DEN + d * 10), 2 * (DEN + d * FEE))
    return d, d * ((d * bound) // 1)


def validate_signal(s):
    d, safe = terms(s["side"], s["mid2"])
    require(integer(s["safe"], 1) == safe and s["d"] == d, "направление или граница")
    require(
        integer(s["width"], 1) == d * (integer(s["p10"], 1) - integer(s["p0"], 1))
        and integer(s["cap"]) == d * (safe - s["p0"]) < s["width"],
        "ценовой отрезок",
    )
    integer(s["signal_ns"])
    require(s["symbol"] in ("AMZN", "INTC", "MSFT"), "бумага")


def validate(c):
    validate_signal(c)
    require(c["shares"] in SIZES and c["delay_ms"] in DELAYS, "размер или задержка")
    require(
        integer(c["arrival_ns"]) == c["signal_ns"] + c["delay_ms"] * 1000000, "время"
    )
    q0, q10 = integer(c["q0"]), integer(c["q10"])
    require(q0 <= q10 <= integer(c["q_hi"]) <= c["shares"], "количество")
    g0, g10 = integer(c["g0"]), integer(c["g10"])
    require((q0 == 0) == (g0 == 0) and (q10 == 0) == (g10 == 0) and g0 <= g10, "суммы")
    require(c["d"] * (g0 - q0 * c["p0"]) <= 0, "вне нулевого лимита")
    n = integer(c["n"])
    total = integer(c["ticks"])
    require(n == q10 - q0 and total == c["d"] * (g10 - g0 - n * c["p0"]), "приращение")
    require(type(c["tail"]) is bool and c["tail"] == (q10 < c["q_hi"]), "край")
    require(n <= total <= n * (c["width"] - int(c["tail"])), "возможные цены")
    return c


def signals():
    """Доступны до получения количеств"""
    rows = json.loads((HERE / "shared/signals.json").read_text(encoding="utf-8"))
    for s in rows:
        validate_signal(s)
    return rows


def cases():
    rows = json.loads((HERE / "shared/pairs.json").read_text(encoding="utf-8"))
    index = {s["signal_id"]: s for s in signals()}
    seen = set()
    for r in rows:
        key = r["signal_id"]
        require(
            key in index and not (set(r) & set(index[key]) - {"signal_id"}), "сигнал"
        )
        c = validate(dict(index[key], **r))
        require(
            c["id"] == f"{key}-{c['shares']}-{c['delay_ms']}" and c["id"] not in seen,
            "ключ",
        )
        seen.add(c["id"])
        yield c
    require(len(seen) == 864 and len(index) == 72, "объем")


def groups():
    by = {}
    for c in cases():
        by.setdefault((c["signal_id"], c["delay_ms"]), []).append(c)
    for (name, delay), rows in sorted(by.items()):
        rows.sort(key=lambda c: c["shares"])
        require(tuple(c["shares"] for c in rows) == SIZES, "размеры")
        yield f"{name}-{delay}", rows


def status(c, lo, hi):
    require(0 <= lo <= hi <= c["shares"], "диапазон")
    return PASS if lo == c["shares"] else FAIL if hi < c["shares"] else UNKNOWN


def all_delays(values):
    require(len(values) == 3 and set(values) <= {PASS, FAIL, UNKNOWN}, "статусы")
    return FAIL if FAIL in values else UNKNOWN if UNKNOWN in values else PASS
