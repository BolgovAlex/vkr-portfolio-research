"""Прием только подготовленных окон R94 и записей подач R91"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

from cost import Book, ZERO

HQ = Path("research/hq_reviews")
SOURCE_SHA = "06b0e4cfadb88bb7b57d702f38baad4527b248ab"
WINDOWS = HQ / "r94/shared/windows.csv"
SUBMISSIONS = HQ / "r91/results/sol_4/output/submissions.csv"
MANIFEST = HQ / "r94/sol_4.sha256"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
WINDOW_ORDER = ("YEAR", "CORE", *(str(i) for i in range(13)))
CASH_OPEN = Fraction(100_000)


def read_csv(root, path):
    with (root / path).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def optional(value):
    return Fraction(value) if value not in ("", "UNKNOWN", None) else None


def count(value):
    return int(value) if value not in ("", "UNKNOWN", None) else None


def iso_day(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Дата вне формата ISO: {value}")
    return value


@dataclass(frozen=True)
class Window:
    year: str
    window: str
    model: str
    start: str
    end: str
    initial: Fraction | None
    final: Fraction | None
    buy: Fraction | None
    sell: Fraction | None
    fees: Fraction | None
    submitted: int | None
    recorded: int | None
    missing: int | None

    @classmethod
    def from_row(cls, row):
        day0, day1 = iso_day(row["start"]), iso_day(row["end"])
        if day0 >= day1:
            raise ValueError(f"Некорректные границы: {day0}, {day1}")
        initial, final, buy, sell, fees = (optional(row[k]) for k in (
            "start_usd", "end_usd", "buy_usd", "sell_usd", "fee_usd",
        ))
        submitted, recorded, missing = (count(row[k]) for k in ("submitted", "recorded", "missing"))
        if any(v is not None and v < 0 for v in (buy, sell, fees, submitted, recorded, missing)):
            raise ValueError("Отрицательная сумма номинала, комиссии или числа подач")
        if submitted is not None and recorded is not None and missing is not None and submitted != recorded + missing:
            raise ValueError("Счетчики подач R94 расходятся")
        if initial is not None and initial <= 0:
            raise ValueError("Неположительный знаменатель окна")
        return cls(row["year"], row["window"], row["model"], day0, day1, initial, final,
                   buy, sell, fees, submitted, recorded, missing)

    @property
    def growth(self):
        return self.final / self.initial if self.final is not None and self.initial is not None else None


@dataclass(frozen=True)
class Order:
    year: str
    model: str
    leaf: str
    signal: str
    date: str
    security: str
    ordinal: int
    side: str
    present: bool
    quantity: int | None
    price: Fraction | None
    nominal: Fraction | None
    fees: Fraction | None
    outcome: str
    fill_record: str
    reason: str
    reference_status: str
    market_outcome: str

    @classmethod
    def from_row(cls, row):
        day = iso_day(row["execution"])
        signal = iso_day(row["signal"])
        year, model, leaf, side = (row[k] for k in ("year", "model", "window", "side"))
        if year not in YEARS or model not in MODELS or side not in {"BUY", "SELL"} or signal >= day:
            raise ValueError(f"Непригодный ключ или сторона: {year}, {model}, {day}")
        proven = row["outcome"] == "FILLED" and row["fill_record"] == "PRESENT"
        if row["recorded"] != str(int(proven)):
            raise ValueError(f"Признак записанного исполнения противоречив: {year}, {model}, {day}")
        qty, price = count(row["filled_signed"]), optional(row["model_price_usd"])
        nominal, fees = optional(row["nominal_usd"]), optional(row["fee_usd"])
        if proven:
            if qty is not None and (qty == 0 or (side == "BUY") != (qty > 0)):
                raise ValueError(f"Знак исполненного количества противоречит стороне: {day}")
            if (price is not None and price <= 0) or (nominal is not None and nominal <= 0) or (
                fees is not None and fees < 0
            ):
                raise ValueError(f"Непригодная цена, номинал или комиссия: {day}")
            if qty is not None and price is not None and nominal is not None and abs(qty) * price != nominal:
                raise ValueError(f"Номинал расходится с ценой и количеством: {day}, {row['security_id']}")
        return cls(year, model, leaf, signal, day, row["security_id"], int(row["ordinal"]), side, proven,
                   qty, price, nominal, fees, row["outcome"], row["fill_record"], row["nonexecution_reason"],
                   row["reference_status"], row["market_outcome"])


@dataclass(frozen=True)
class Ledger:
    submitted: int
    recorded: int
    nominal: Fraction | None
    fees: Fraction | None

    @property
    def missing(self):
        return self.submitted - self.recorded


def sum_known(values):
    total = ZERO
    for value in values:
        if value is None:
            return None
        total += value
    return total


def flow(rows):
    recorded = [row for row in rows if row.present]
    return Ledger(len(rows), len(recorded), sum_known(row.nominal for row in recorded),
                  sum_known(row.fees for row in recorded))


@dataclass(frozen=True)
class Audit:
    window: Window
    buy: Ledger
    sell: Ledger
    status: str
    reason: str
    counts_reconciled: bool
    nominal_reconciled: bool

    @property
    def total(self):
        return sum_known((self.buy.nominal, self.sell.nominal))

    @property
    def fees(self):
        return sum_known((self.buy.fees, self.sell.fees))

    def ratio(self, nominal):
        return nominal / self.window.initial if self.nominal_reconciled and nominal is not None and (
            self.window.initial is not None
        ) else None

    @property
    def book(self):
        a, b = self.ratio(self.buy.nominal), self.ratio(self.sell.nominal)
        growth = self.window.growth
        if self.status == "STOP" or growth is None or a is None or b is None:
            return None
        return Book(growth, a, b)


@dataclass(frozen=True)
class Inputs:
    windows: dict[tuple[str, str, str], Window]
    dates: dict[tuple[str, str], tuple[str, str]]
    orders: tuple[Order, ...]

    def events(self, year, model, label):
        start, end = self.dates[year, label]
        return [r for r in self.orders if r.year == year and r.model == model and start < r.date <= end]

    def audit(self, year, model, label):
        if (window := self.windows.get((year, label, model))) is None:
            start, end = self.dates[year, label]
            window = Window(year, label, model, start, end, None, None, None, None, None, None, None, None)
        return check_window(window, self.events(year, model, label))


def check_window(window, rows):
    buy, sell = (flow([r for r in rows if r.side == side]) for side in ("BUY", "SELL"))
    measured = (buy.submitted + sell.submitted, buy.recorded + sell.recorded, buy.missing + sell.missing)
    expected = window.submitted, window.recorded, window.missing
    counts_ok = measured == expected
    amounts = buy.nominal, sell.nominal
    declared = window.buy, window.sell
    amounts_ok = counts_ok and None not in amounts and amounts == declared
    status, reason = "OK", ""
    if window.submitted is None:
        status, reason = "UNKNOWN", "WINDOW_OR_COUNTS_MISSING"
    elif measured[0] < window.submitted:
        status, reason = "UNKNOWN", "SUBMISSION_ROWS_MISSING"
    elif not counts_ok:
        status = "UNKNOWN" if None in expected and measured[0] == window.submitted else "STOP"
        reason = "SUBMISSION_COUNTS_INCOMPLETE" if status == "UNKNOWN" else "SUBMISSION_COUNTS_CONFLICT"
    elif any(a is not None and b is not None and a != b for a, b in zip(amounts, declared, strict=True)):
        status, reason = "STOP", "NOMINAL_CONFLICT"
    elif not amounts_ok:
        status, reason = "UNKNOWN", "RECORDED_NOMINAL_MISSING"
    elif (fee := sum_known((buy.fees, sell.fees))) is None or window.fees is None:
        status, reason = "UNKNOWN", "RECORDED_FEE_MISSING"
    elif fee != window.fees:
        status, reason = "STOP", "RECORDED_FEE_CONFLICT"
    elif window.growth is None:
        status, reason = "UNKNOWN", "WINDOW_NAV_MISSING"
    return Audit(window, buy, sell, status, reason, counts_ok, amounts_ok)


def load(root: Path) -> Inputs:
    windows, all_dates = {}, defaultdict(set)
    for row in read_csv(root, WINDOWS):
        w = Window.from_row(row)
        key = w.year, w.window, w.model
        if key in windows or w.year not in YEARS or w.window not in WINDOW_ORDER or w.model not in MODELS:
            raise ValueError(f"Неверный или повторный ключ окна: {key}")
        windows[key] = w
        all_dates[w.year, w.window].add((w.start, w.end))
        if w.window == "YEAR" and w.initial is not None and w.initial != CASH_OPEN:
            raise ValueError(f"Стартовый NAV YEAR противоречит паспорту: {key}")
    if any(len(all_dates[y, w]) != 1 for y in YEARS for w in WINDOW_ORDER):
        raise ValueError("Нет общих границ окон трех книг")
    dates = {key: next(iter(bounds)) for key, bounds in all_dates.items()}
    for y in YEARS:
        leaves = [dates[y, str(i)] for i in range(13)]
        if any(a[1] != b[0] for a, b in zip(leaves, leaves[1:])) or (
            dates[y, "YEAR"] != (leaves[0][0], leaves[-1][1]) or
            dates[y, "CORE"] != (leaves[1][0], leaves[11][1])
        ):
            raise ValueError(f"Вложенные окна R94 расходятся: {y}")

    orders, known = [], set()
    for row in read_csv(root, SUBMISSIONS):
        r = Order.from_row(row)
        key = r.year, r.model, r.date, r.ordinal
        bound = dates.get((r.year, r.leaf))
        if key in known or bound is None or r.leaf in {"YEAR", "CORE"} or not bound[0] < r.date <= bound[1] or (
            bound != (row["start"], row["end"])
        ):
            raise ValueError(f"Неверная или повторная подача R91: {key}")
        known.add(key)
        orders.append(r)
    return Inputs(windows, dates, tuple(sorted(orders, key=lambda r: (r.year, r.date, r.model, r.ordinal))))
