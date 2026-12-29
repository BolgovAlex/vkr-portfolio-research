"""Точные запасы, нарушения и длительность на опубликованных стадиях TEST."""

from dataclasses import dataclass
from fractions import Fraction


PHASES = ("old", "before_rights", "trade", "close")
PREVIOUS_PHASES = ("old", "trade", "close")
CLASSES = ("pass", "only80", "only10", "both")
CAUSES = ("80", "10", "both", "union")
GATES = ("ADMITTED", "SALE_FAILED", "NO_GUARANTEE")
USD_SCALE = 10_000_000


@dataclass(frozen=True)
class Phase:
    nav: int
    s80: int
    s10: int

    @property
    def category(self):
        return classify(self.s80, self.s10)

    def breaches(self, cause):
        return matches(self.category, cause)

    def deficit(self, cause):
        if not self.breaches(cause):
            return 0
        if cause == "80":
            return -self.s80
        if cause == "10":
            return -self.s10
        return -min(self.s80, self.s10)


def classify(s80, s10):
    """Категория нарушения, нулевой запас допустим."""
    if s80 is None or s10 is None:
        raise ValueError("UNKNOWN: отсутствует запас")
    if type(s80) is not int or type(s10) is not int:
        raise ValueError("STOP: запас должен быть целым")
    return CLASSES[(s80 < 0) + 2 * (s10 < 0)]


def matches(category, cause):
    return category in {
        "80": ("only80", "both"), "10": ("only10", "both"),
        "both": ("both",), "union": ("only80", "only10", "both"),
    }[cause]


def measure_phases(row, previous=False):
    """Стоимости и два запаса на известных стадиях одной строки."""
    pre = row["nav"] - row["fee"] - row["slippage"]
    trade = pre + row["earned"]
    close = row["nav_after"]
    if trade + row["revaluation"] != close or row["earned"] < 0:
        raise ValueError("STOP: не сходится тождество NAV по стадиям")
    financial = dict(old=row["nav"], before_rights=pre, trade=trade, close=close)
    names = PREVIOUS_PHASES if previous else PHASES
    phases = {name: Phase(financial[name], row[name + "80"], row[name + "10"]) for name in names}
    if any(p.nav <= 0 for p in phases.values()):
        raise ValueError("STOP: NAV стадии должен быть положительным")
    if not previous:
        before = phases["before_rights"]
        if (before.s80 + 8 * row["earned"], before.s10 + row["earned"]) != (
            phases["trade"].s80, phases["trade"].s10
        ):
            raise ValueError("STOP: изменение запасов при начислении прав не сходится")
    return phases


def marked_slacks(nav, holdings):
    """Проверка двух запасов по опубликованным стоимостям позиций."""
    return 8 * nav - 10 * sum(holdings.values()), nav - 10 * max(holdings.values(), default=0)


def phase_counts(phases):
    counts = dict.fromkeys(CLASSES, 0)
    for p in phases:
        counts[p.category] += 1
    return dict(
        steps=sum(counts.values()), **counts,
        breach80=counts["only80"] + counts["both"], breach10=counts["only10"] + counts["both"],
        union=sum(counts[c] for c in CLASSES if c != "pass"),
    )


def longest(steps):
    """Наибольшая длина серии смежных шагов и ее первые границы при ничьей."""
    best = (0, None, None)
    start = end = None
    for step in sorted(set(steps)):
        if end is None or step != end + 1:
            start = step
        end = step
        length = end - start + 1
        if length > best[0]:
            best = (length, start, end)
    return best


def deficit_extrema(by_step, cause):
    breached = [(step, p) for step, p in by_step if p.breaches(cause)]
    length, start, end = longest(step for step, _ in breached)
    if breached:
        usd_step, usd_p = max(breached, key=lambda x: (x[1].deficit(cause), -x[0]))
        bps_step, bps_p = max(breached, key=lambda x: (Fraction(x[1].deficit(cause), x[1].nav), -x[0]))
        dollar = Fraction(usd_p.deficit(cause), USD_SCALE)
        bps = Fraction(1000 * bps_p.deficit(cause), bps_p.nav)
        usd_nav, bps_nav = usd_p.nav, bps_p.nav
    else:
        usd_step = bps_step = usd_nav = bps_nav = None
        dollar = bps = Fraction(0)
    return dict(
        breaches=len(breached), longest=length, start=start, end=end,
        max_usd=dollar, usd_step=usd_step, usd_phase_nav_micro=usd_nav,
        max_bps=bps, bps_step=bps_step, bps_phase_nav_micro=bps_nav,
    )


def guarantee_delta(row, phases):
    """Разность реального исхода TEST и нижней границы только при ADMITTED."""
    if row["gate"] != "ADMITTED":
        return None
    before = phases["before_rights"]
    g80, g10 = row["guarantee80"], row["guarantee10"]
    if g80 is None or g10 is None:
        raise ValueError("UNKNOWN: гарантия отсутствует при ADMITTED")
    actual = (before.s80 - g80, before.s10 - g10)
    if min(g80, g10, *actual) < 0:
        raise ValueError("STOP: гарантия при ADMITTED не подтвердилась")
    return actual
