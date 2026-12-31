"""Применение контрастов к зафиксированному потоку без переноса проб"""

from dataclasses import dataclass
from math import fsum, isfinite, log

from r135 import feed
from r135.results.sol_2.api import compare


PAIRS = (("logit", "low_vol"), ("logit", "tenure"), ("logit", "keep"), ("low_vol", "keep"))
BOOKS = ("logit", "low_vol", "tenure", "keep")
METRICS = ("lost_value", "lost_mass", "growth", "simple", "sale_fee")
TRANSFER = frozenset(("lost_value", "lost_mass", "sale_fee"))
END = "2021-12-31"
FAILURES = (ValueError, KeyError, TypeError, ArithmeticError, OSError)


class Invalid(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


@dataclass(frozen=True)
class Effect:
    values: dict[str, float | None]
    left_move: float
    right_move: float
    distinct: bool
    error_log: float | None
    error_usd: float | None


@dataclass(frozen=True)
class Month:
    day: str
    end: str
    ready: bool
    link_ok: bool
    rank_ok: bool
    next_ready: bool | None
    nav_h: float
    prior: str
    effects: dict[tuple[str, str], Effect]


def _cash_at_close(weights, returns, nav, fee):
    cash = (1 - fee - fsum(weights)) * nav
    equities = fsum(w * nav * (1 + returns[i]) for i, w in enumerate(weights) if w > 0)
    return fsum((cash, equities))


def dollar_check(row, left, right, result):
    if result["growth"] is None:
        return None, None
    nav, fee = row["order"]["nav"], row["order"]["fee"]
    a = _cash_at_close(row["weights"][left], row["actual"], nav, fee)
    b = _cash_at_close(row["weights"][right], row["actual"], nav, fee)
    require(a > 0 and b > 0, "USD_NAV")
    log_error = abs((log(a) - log(b)) - result["growth"])
    usd_error = abs((a - b) - nav * result["simple"])
    require(log_error <= 1e-10 and usd_error <= max(1e-8, nav * 1e-12), "USD_IDENTITY")
    return log_error, usd_error


def moves_check(row):
    """Проверить общую базу действия и сохранить исходные размеры переводов"""
    order = row["order"]
    weights = row["weights"]
    t, f = order["turnover"], order["fee"]
    x, c, e = tuple(order["x"]), tuple(order["c"]), order["e"]
    require(tuple(weights["keep"]) == x and len(c) == len(x), "REFERENCE_H")
    require(isfinite(t) and t >= 0 and isfinite(f) and 0 <= f < 1 and abs(t * feed.FEE - f) <= feed.TOL,
            "COMMON_FEE")
    expected = fsum(x)
    sizes = {"keep": 0.0}
    for model in BOOKS[:-1]:
        move = row["moves"][model]
        saved = tuple(weights[model])
        require(len(saved) == len(x) and all(isfinite(w) and 0 <= w <= 0.1 * (1 - f) + feed.TOL for w in saved),
                "WEIGHT_LIMIT")
        turnover = fsum((e, *(abs(a - b) for a, b in zip(saved, c))))
        require(abs(fsum(saved) - expected) <= feed.TOL and abs(turnover - t) <= feed.TOL, "COMMON_EXPOSURE_OR_TURNOVER")
        if move is None:
            require(saved == x, "WEIGHTS_WITHOUT_MOVE")
            sizes[model] = 0.0
            continue
        i, j, d = move
        require(type(i) is int and type(j) is int and 0 <= i < len(saved) and 0 <= j < len(saved)
                and i != j and isfinite(d) and 0 < d <= feed.LIMIT, "MOVE_SHAPE")
        require(all(abs(saved[k] - (w - d if k == i else w + d if k == j else w)) <= feed.TOL
                    for k, w in enumerate(x)), "MOVE_IDENTITY")
        sizes[model] = float(d)
    return sizes


def measure(row, expected_day, expected_end, last):
    require((row["day"], row["end"]) == (expected_day, expected_end), "CALENDAR")
    ready, rank_ok, link_ok = row["ready"], row["rank_ok"], row["link_ok"]
    require(all(type(flag) is bool for flag in (ready, rank_ok, link_ok)) and (ready or not (rank_ok or link_ok)),
            "ADMISSION")
    next_ready, lost = row["next_ready"], row["lost"]
    if last:
        require(next_ready is None and lost is None, "RIGHT_CENSOR")
    else:
        require(type(next_ready) is bool and (lost is not None) == ready, "NEXT_STATE")
        if ready and not next_ready:
            require(all(flag == 1 for flag in lost), "COMMON_REFUSAL_MASK")
    nav, prior = row["order"]["nav"], row["order"]["prior"]
    require(isfinite(nav) and nav > 0 and prior in ("STRICT", "FLAT"), "REFERENCE_STATE")
    effects = {}
    if link_ok:
        amounts = moves_check(row)
        for left, right in PAIRS:
            stats = compare(row, left, right)
            err_log, err_usd = dollar_check(row, left, right, stats)
            distinct = tuple(row["weights"][left]) != tuple(row["weights"][right])
            effects[left, right] = Effect(stats, amounts[left], amounts[right], distinct, err_log, err_usd)
    return Month(expected_day, expected_end, ready, link_ok, rank_ok, next_ready, nav, prior, effects)


def collect(rows, grid, strict_end):
    samples = []
    day = None
    scope = dict(signals=0, ready=0, strict_signals=0, strict_ready=0, strict_rank_ok=0, strict_link_ok=0)
    stop = None
    source = iter(rows)
    try:
        for i, (day, end) in enumerate(grid):
            row = next(source, None)
            require(row is not None, "MISSING_SIGNAL")
            month = measure(row, day, end, i == len(grid) - 1)
            samples.append(month)
            strict = end <= strict_end
            scope["signals"] += 1
            scope["ready"] += int(month.ready)
            scope["strict_signals"] += int(strict)
            scope["strict_ready"] += int(strict and month.ready)
            scope["strict_rank_ok"] += int(strict and month.rank_ok)
            scope["strict_link_ok"] += int(strict and month.link_ok)
        require(next(source, None) is None, "EXTRA_SIGNAL")
    except FAILURES as error:
        stop = dict(status="STOP", day=day, reason=getattr(error, "reason", type(error).__name__))
    return samples, scope, stop


def read(root):
    grid = tuple(zip(feed.DAYS, (*feed.DAYS[1:], END), strict=True))
    return collect(feed.walk(root, lambda s: {}), grid, feed.STRICT_END)
