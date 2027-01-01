"""R202. Допустимые суммы и оценка неполного заказа в разные моменты"""

from pathlib import Path
from fractions import Fraction as Q
import json

HERE = Path(__file__).resolve().parent
INPUTS = tuple(
    "research/hq_reviews/r201/" + n
    for n in (
        "feed.py",
        "shared/signals.json",
        "shared/pairs.json",
        "acceptance/output/pairs.csv",
    )
)
FEE = 3
DEN = 10000
BUDGET = 10
PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
HALF_HOUR_NS = 1800 * 10**9
DELAYS = (0, 100, 1000)
SIZES = (100, 500, 2000, 10000)


def require(cond, why, kind="STOP"):
    if not cond:
        raise ValueError(f"{kind} {why}")


def cases():
    """Снимок прихода. Здесь еще нет следующей получасовой отметки"""
    rows = json.loads((HERE / "shared/execution.json").read_text(encoding="utf-8"))
    require(len(rows) == len({r["id"] for r in rows}) == 864, "состав")
    yield from rows


def marks():
    """Отдельное открытие будущего для оценки. Удвоенная середина в центах либо None"""
    return json.loads((HERE / "shared/marks.json").read_text(encoding="utf-8"))


def sections(c, q):
    """Границы валового оборота в целых центах при данном количестве по защитной цене"""
    require(type(q) is int and c["lo"] <= q <= c["hi"], "количество")
    d = c["d"]
    if q > c["visible_hi"]:
        require(
            c["tail_possible"] and c["edge"] < c["cap"] and c["visible_hi"] == c["q10"],
            "скрытая часть",
        )
        a, b = sorted(c["p0"] + d * t for t in (c["edge"] + 1, c["cap"]))
        x = q - c["q10"]
        return c["g10"] + x * a, c["g10"] + x * b
    left = q - c["q0"]
    low = high = c["g0"]
    for m, total, L, U in c["blocks"]:
        k = min(m, left)
        left -= k
        # Суммы расстояний принятых акций при фиксированной длине префикса
        first = max(k * L, total - (m - k) * U)
        last = min(k * min(U, c["cap"]), total - (m - k) * max(L, c["cap"] + 1))
        require(first <= last, "несовместимые блоки")
        a, b = sorted((d * first, d * last))
        low += k * c["p0"] + a
        high += k * c["p0"] + b
    require(left == 0 and 0 <= low <= high, "валовая сумма")
    return low, high


def cost(c, q, gross, next_mid2):
    """Потеря в центах на весь заказ. Границы допустимых сумм проверяются отдельно"""
    n = c["shares"]
    require(
        type(q) is int
        and 0 <= q <= n
        and type(gross) is int
        and gross >= 0
        and ((q == 0) == (gross == 0)),
        "сумма или количество",
    )
    if q < n:
        require(next_mid2 is not None, "нет последующей оценки", UNKNOWN)
        require(type(next_mid2) is int and next_mid2 > 0, "отметка")
    rest2 = (n - q) * (next_mid2 - c["mid2"]) if q < n else 0
    return Q(c["d"] * (2 * gross - q * c["mid2"] + rest2), 2) + Q(FEE * gross, DEN)


def bp(c, cents):
    """Базисные пункты от полного заказа при исходной середине"""
    return Q(2 * DEN * cents, c["shares"] * c["mid2"])


def status(lo_bp, hi_bp):
    require(lo_bp <= hi_bp, "порядок границ")
    return PASS if hi_bp <= BUDGET else FAIL if lo_bp > BUDGET else UNKNOWN
