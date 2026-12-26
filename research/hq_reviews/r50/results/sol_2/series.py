"""Точные ряды R50, экономические вклады и метрики периода."""

from collections import defaultdict
import csv
from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
INPUTS = "research/hq_reviews/r50/inputs"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M", "CASH")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
PERIODS = {"WHOLE": (0, 40), "JAN": (0, 21), "FEB": (21, 40)}
DATES = {"2019-12-31": 0, "2020-01-02": 1, "2020-01-31": 21, "2020-02-03": 22, "2020-02-28": 40}
EXECUTION_DATES = {"2020-01-02": "FIRST_EXECUTION", "2020-02-03": "SECOND_EXECUTION"}
PER_USD = 1_000_000
PER_CENT = 10_000
START = 100_000 * PER_USD
PRECISION = Context(prec=50, rounding=ROUND_HALF_EVEN)


def digest(raw):
    return sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))


def ratio(number):
    f = Fraction(number)
    return f"{f.numerator}/{f.denominator}"


def decimal_value(number):
    f = Fraction(number)
    with localcontext(PRECISION):
        return Decimal(f.numerator) / Decimal(f.denominator)


def log_bp(factor):
    with localcontext(PRECISION):
        return decimal_value(factor).ln() * 10_000


def decimal_text(value):
    with localcontext(PRECISION):
        return format(value, ".6f")


@dataclass(frozen=True)
class Level:
    date: str
    step: int
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int


@dataclass(frozen=True)
class Trade:
    qty: int
    price: int
    fee: int

    @property
    def nominal(self):
        return self.qty * self.price * PER_CENT


def load(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    raw = {}
    for name, h in pins.items():
        data = (root / name).read_bytes()
        if digest(data) != h:
            raise ValueError(f"input_hash: {name}")
        raw[name] = data
    handoff = {
        path: h for h, path in (line.split() for line in raw[f"{INPUTS}/handoff.sha256"].decode().splitlines())
    }
    if len(rows(raw[f"{INPUTS}/kit.csv"])) != 16 or any(pins[path] != h for path, h in handoff.items()):
        raise ValueError("R50 manifest differs")
    return decode(rows(raw[f"{INPUTS}/panel.csv"]), rows(raw[f"{INPUTS}/trades.csv"]))


def decode(panel, fills):
    by_model = {model: {} for model in MODELS[:-1]}
    for row in panel:
        model, step = row["model"], int(row["step"])
        level = Level(
            row["date"], step, *(int(row[f"{field}_micro"]) for field in ("cash", "pending", "rights", "equity", "nav"))
        )
        if (
            row["scope"] != SCOPE or model not in by_model or step in by_model[model]
            or row["source"] != ("R25" if step <= 22 else "R33")
            or min(level.cash, level.pending, level.rights, level.equity) < 0
            or level.nav <= 0 or level.nav != level.cash + level.pending + level.rights + level.equity
        ):
            raise ValueError(f"invalid or duplicate panel level: {model} {step}")
        by_model[model][step] = level

    levels = {}
    for model, data in by_model.items():
        if data.keys() != set(range(41)):
            raise ValueError(f"incomplete panel steps: {model}")
        levels[model] = tuple(data[i] for i in range(41))
    dates = tuple(day.date for day in levels["H"])
    if (
        dates != tuple(sorted(set(dates))) or any(dates[step] != date for date, step in DATES.items())
        or any(tuple(day.date for day in book) != dates for book in levels.values())
        or any(book[0] != Level(dates[0], 0, START, 0, 0, 0, START) for book in levels.values())
    ):
        raise ValueError("panel common dates or starting cash differ")
    levels["CASH"] = tuple(Level(date, i, START, 0, 0, 0, START) for i, date in enumerate(dates))

    seen, groups = set(), defaultdict(list)
    for row in fills:
        model, date, sid = (row[field] for field in ("model", "execution", "security_id"))
        key = model, date, sid
        trade = Trade(int(row["signed_qty"]), int(row["price_cents"]), int(row["commission_micro"]))
        if (
            row["scope"] != SCOPE or model not in by_model or date not in EXECUTION_DATES
            or key in seen or not sid or not trade.qty or trade.price <= 0 or trade.fee < 0
            or row["signal"] != ("2019-12-31" if date == "2020-01-02" else "2020-01-31")
        ):
            raise ValueError(f"invalid or duplicate execution: {key}")
        seen.add(key)
        groups[model, date].append(trade)
    if len(seen) != 64 or groups.keys() != {(model, date) for model in by_model for date in EXECUTION_DATES}:
        raise ValueError("execution coverage differs")
    return levels, dict(groups)


@dataclass(frozen=True)
class Movement:
    before: Level
    after: Level
    trade_count: int
    turnover: int
    signed_nominal: int
    stock: int
    rights_grant: int
    payments: int
    proceeds_settled: int
    fees: int

    @property
    def gain(self):
        return self.after.nav - self.before.nav


def movement(before, after, trades):
    net = sum(trade.nominal for trade in trades)
    fees = sum(trade.fee for trade in trades)
    pending_change = after.pending - before.pending
    cash_change = after.cash - before.cash
    payments = cash_change + pending_change + net + fees
    rights_grant = after.rights - before.rights + payments
    net_sales = sum(-trade.nominal - trade.fee for trade in trades if trade.qty < 0)
    settled = net_sales - pending_change
    stock = after.equity - before.equity - net
    if min(payments, rights_grant, settled) < 0 or after.nav - before.nav != stock + rights_grant - fees:
        raise ValueError(f"economic movement does not reconcile: {after.date}")
    return Movement(
        before, after, len(trades), sum(abs(trade.nominal) for trade in trades),
        net, stock, rights_grant, payments, settled, fees,
    )


@dataclass(frozen=True)
class Episode:
    peak: Level
    first_underwater: Level
    trough: Level
    recovery: Level | None
    end: Level

    @property
    def depth(self):
        return Fraction(self.peak.nav - self.trough.nav, self.peak.nav)

    @property
    def underwater(self):
        return self.end.step - self.first_underwater.step + (self.recovery is None)


def episodes(levels):
    peak, start, trough = levels[0], None, None
    result = []
    for day in levels[1:]:
        if day.nav >= peak.nav:
            if start is not None:
                result.append(Episode(peak, start, trough, day, day))
                start = trough = None
                peak = day
            elif day.nav > peak.nav:
                peak = day
        elif start is None:
            start = trough = day
        elif day.nav < trough.nav:
            trough = day
    if start is not None:
        result.append(Episode(peak, start, trough, None, levels[-1]))
    return tuple(result)


def drawdown_series(levels):
    peak = levels[0].nav
    result = []
    for day in levels:
        peak = max(peak, day.nav)
        result.append(Fraction(peak - day.nav, peak))
    return result


@dataclass(frozen=True)
class Period:
    start: Level
    end: Level
    movements: tuple[Movement, ...]
    returns: tuple[Fraction, ...]
    variance: Fraction
    volatility: Decimal
    episodes: tuple[Episode, ...]

    @property
    def factor(self):
        return Fraction(self.end.nav, self.start.nav)

    @property
    def worst(self):
        return max(self.episodes, key=lambda e: e.depth, default=None)

    @property
    def longest(self):
        return max(self.episodes, key=lambda e: e.underwater, default=None)

    @property
    def drawdown(self):
        return self.worst.depth if self.worst else Fraction(0)

    @property
    def turnover(self):
        return sum(day.turnover for day in self.movements)

    @property
    def fees(self):
        return sum(day.fees for day in self.movements)

    def exposures(self):
        n = len(self.movements)
        return {
            component: sum(
                Fraction(getattr(day.before, component), day.before.nav) for day in self.movements
            ) / n for component in ("equity", "cash", "pending", "rights")
        }


def statistics(levels, movements):
    rtn = tuple(Fraction(day.gain, day.before.nav) for day in movements)
    if len(rtn) < 2:
        raise ValueError("sample volatility requires two transitions")
    mean = sum(rtn) / len(rtn)
    variance = sum((x - mean) ** 2 for x in rtn) / (len(rtn) - 1)
    with localcontext(PRECISION):
        volatility = decimal_value(variance).sqrt()
    return Period(levels[0], levels[-1], tuple(movements), rtn, variance, volatility, episodes(levels))


def analyze(levels, fills):
    daily = {
        model: tuple(movement(a, b, fills.get((model, b.date), ())) for a, b in zip(book, book[1:]))
        for model, book in levels.items()
    }
    periods = {
        (period, model): statistics(levels[model][a:b + 1], daily[model][a:b])
        for period, (a, b) in PERIODS.items() for model in MODELS
    }
    return daily, periods
