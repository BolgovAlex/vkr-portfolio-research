"""Завершенные счета M03 R2 для разбора условий S01. Никаких новых решений"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from functools import lru_cache
import gzip
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "completion/m03_s01_monthly_replay_r2"
ISRG = "CUSIP.46120E602"
KEYS = ("H", "M1", "M3", "M10")
CONTROLS = KEYS[1:]
START = "2017-03-31"
END = "2019-04-01"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def fmt(x, digits=8):
    if x is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 70
        v = (
            Decimal(x.numerator) / Decimal(x.denominator)
            if isinstance(x, Q)
            else Decimal(x)
        )
        require(v.is_finite(), "величина")
        return f"{v:.{digits}f}"


def exact(q):
    if q is None:
        return None
    x = Q(q)
    return [x.numerator, x.denominator]


@dataclass(frozen=True)
class Balance:
    date: str
    cash: Q
    sales: Q
    rights: Q
    equity: Q
    nav: Q


@dataclass(frozen=True)
class Book:
    key: str
    daily: tuple[Balance, ...]
    decisions: dict
    orders: dict
    fills: tuple
    refusals: dict
    evidence: dict
    schedule: tuple

    @property
    def end(self):
        return self.daily[-1]


@dataclass(frozen=True)
class Pair:
    h: Book
    m: Book
    stats: dict

    @property
    def key(self):
        return "H-" + self.m.key


def _balance(row):
    x = Balance(
        row["date"],
        *(
            Q(row[k + "_usd"])
            for k in (
                "settled_cash",
                "unsettled_sales",
                "dividend_receivables",
                "marked_positions",
                "nav",
            )
        ),
    )
    require(x.nav > 0 and x.nav == x.cash + x.sales + x.rights + x.equity, "состав NAV")
    return x


def _book(key, source, method):
    trace = source["rerun"]
    x = trace["methods"][method]
    require(x["stop"] is None and x["common_marks"] == 503, "незавершенная книга")
    daily = tuple(map(_balance, x["daily_common"]))
    days = tuple(d.date for d in daily)
    require(
        len(days) == 503
        and days == tuple(sorted(set(days)))
        and days[0] == START
        and days[-1] == END
        and daily[0].nav == 100000,
        "даты счета",
    )
    decisions = x["decisions"]
    rows = x["orders_common"]
    require(
        len(rows) == len(decisions) == 25
        and tuple(k for k, _ in rows) == tuple(sorted(decisions)),
        "решения",
    )
    dates = tuple(decisions[k]["after_trade"]["execution_session"] for k, _ in rows)
    require(
        all(
            t in days and d in days and t < d
            for (t, _), d in zip(rows, dates, strict=True)
        ),
        "даты исполнения",
    )
    schedule = tuple(map(tuple, trace["completed_months_schedule"]))
    require(
        schedule == tuple(zip(dates, dates[1:])) and dates == tuple(sorted(set(dates))),
        "интервалы",
    )
    return Book(
        key,
        daily,
        decisions,
        dict(rows),
        tuple(map(tuple, x["fills_common"])),
        x["execution_refusals_full_trace"],
        source["retained_isrg_evidence"],
        schedule,
    )


@lru_cache(maxsize=1)
def _load():
    comparison = json.loads(
        (ROOT / "comparison.json").read_bytes(), parse_float=Decimal
    )
    require(
        comparison["development_only"]
        and not comparison["candidate_or_gamma_selected"]
        and not comparison["reserved_outcomes_read"],
        "область сравнения",
    )
    books = {}
    stats = {}
    for gamma in (1, 3, 10):
        with gzip.open(ROOT / f"gamma_{gamma}.json.gz", "rt", encoding="utf-8") as f:
            data = json.load(f, parse_float=Decimal)
        require(
            data["gamma"] == gamma
            and data["execution_fee_bps"] == 10
            and data["fixed_position_path_risk_only"]
            and not data["reserved_outcomes_read"]
            and not data["final_candidate_selected"],
            "параметры архива",
        )
        k = "M" + str(gamma)
        books[k] = _book(k, data, "markowitz")
        if gamma == 3:
            books["H"] = _book("H", data, "kelly")
        stats[k] = comparison["kelly_against_each_markowitz_gamma"][str(gamma)]
    for k in CONTROLS:
        m = books[k]
        v = stats[k]
        require(
            v["status"] == "complete_conditional_development"
            and [r.date for r in m.daily] == [r.date for r in books["H"].daily],
            "общие даты",
        )
        periods = tuple(
            (p["start_after_execution"], p["end_after_execution"])
            for p in v["complete_post_execution_periods"]
        )
        require(
            periods == m.schedule == books["H"].schedule and len(periods) == 24,
            "полные интервалы",
        )
        for a, b in (("markowitz", m), ("kelly", books["H"])):
            require(
                Q(v["execution"][a]["terminal_nav_usd"]) == b.end.nav, "связь итогов"
            )
    return books, stats


def book(key):
    require(key in KEYS, "код книги")
    return _load()[0][key]


def pair(key):
    require(key in CONTROLS, "контроль")
    return Pair(book("H"), book(key), _load()[1][key])


def cases():
    for k in CONTROLS:
        yield pair(k)
