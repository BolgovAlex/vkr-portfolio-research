"""Денежный учет одного владельца по архивному составу R167"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r167 import feed

HURDLE = Fraction(201, 200) ** 45


@dataclass(frozen=True, slots=True)
class Payment:
    debit: Fraction
    credited: Fraction
    receivable: Fraction
    after_purchase: Fraction

    @property
    def after_settlement(self):
        return self.after_purchase + self.receivable

    @property
    def funded(self):
        return self.after_purchase >= -feed.EPS


@dataclass(frozen=True, slots=True)
class Close:
    cash: Fraction
    nav: Fraction
    saving: Fraction
    pool_nav: Fraction
    first_nav: Fraction


def payment(buys, sales, cash, rho):
    debit = (1 + feed.F) * buys
    revenue = (1 - feed.F) * sales
    credited = rho * revenue
    return Payment(debit, credited, revenue - credited, cash + credited - debit)


def _half(a, b):
    return feed.HALF * (a + b)


def _flow(book):
    buy = sum((x for x in book["d"] if x > 0), feed.ZERO)
    sell = book["E"] + sum((-x for x in book["d"] if x < 0), feed.ZERO)
    feed.require((buy, sell) == (book["P"], book["S"])
                 and sum(book["old"], feed.ZERO) + book["E"] + book["C"] == book["nav"],
                 "Денежный баланс исходной книги")
    cash = payment(buy, sell, book["C"], feed.ONE)
    feed.require(cash.funded and cash.after_purchase + sum(book["target"], feed.ZERO)
                 == book["nav"] - feed.F * (buy + sell), "Полная оплата исходной книги")
    return cash.after_purchase


def _signal(a, b, pair, previous):
    saved = previous.saving if previous else feed.ZERO
    d = tuple(_half(x, y) for x, y in zip(a["d"], b["d"], strict=True))
    old = tuple(_half(x, y) for x, y in zip(a["old"], b["old"], strict=True))
    target = tuple(_half(x, y) for x, y in zip(a["target"], b["target"], strict=True))
    buys = sum((x for x in d if x > 0), feed.ZERO)
    exits = _half(a["E"], b["E"])
    sales = exits + sum((-x for x in d if x < 0), feed.ZERO)
    gross_buys, gross_sales = (_half(a[k], b[k]) for k in ("P", "S"))
    crossed = gross_buys - buys
    saving = feed.F * (gross_buys + gross_sales - buys - sales)
    n, c = (_half(a[k], b[k]) for k in ("nav", "C"))
    feed.require(d == pair["d"] and tuple(x + y for x, y in zip(old, d, strict=True)) == target
                 and crossed >= 0 and crossed == gross_sales - sales
                 and saving == 2 * feed.F * crossed,
                 "Сохранение позиций и исключение встречных заявок")
    expected = dict(
        N=n, C=c, E=exits, P=buys, S=sales, gross_p=gross_buys, gross_s=gross_sales,
        X=crossed, saving=saving, K=saved, cap=n + saved - feed.F * (buys + sales),
    )
    feed.require(all(pair[k] == v for k, v in expected.items()), "Перенос экономии и заявки")
    if previous is not None:
        feed.require(abs(previous.cash - (c + saved)) <= n * feed.REL
                     and abs(previous.nav - (n + saved)) <= n * feed.REL,
                     "Связь кассы и капитала со следующим сигналом")


def _close(pair, book_cash_a, book_cash_b, close_a, close_b):
    net = payment(pair["P"], pair["S"], pair["C"] + pair["K"], feed.ONE)
    pool = payment(pair["gross_p"], pair["gross_s"], pair["C"], feed.ONE)
    feed.require(net.funded and pool.funded
                 and all(type(v) in (Fraction, int) and v > 0 for v in (close_a, close_b)),
                 "Полный зачет или следующее закрытие")
    feed.require(min(close_a - book_cash_a, close_b - book_cash_b) >= -pair["N"] * feed.REL,
                 "Стоимость акций на закрытии")
    pool_nav = _half(close_a, close_b)
    stocks = _half(close_a - book_cash_a, close_b - book_cash_b)
    saving = pair["K"] + pair["saving"]
    nav = net.after_purchase + stocks
    feed.require(pool.after_purchase == _half(book_cash_a, book_cash_b)
                 and net.after_purchase - pool.after_purchase == saving
                 and nav == pool_nav + saving, "Сверка кассы и стоимости при полном зачете")
    return Close(net.after_purchase, nav, saving, pool_nav, close_a)


def _sign(x):
    return (x > 0) - (x < 0)


def terminal_status(close):
    """Эффект комиссии отдельно от результата смешения двух книг"""
    ratio = 1 + close.saving / close.pool_nav
    return {
        "benchmark": ratio**2 >= HURDLE,
        "rank_changed": _sign(close.pool_nav - close.first_nav) != _sign(close.nav - close.first_nav),
    }


def evaluate(rows):
    result = {
        name: {"n": 0, "crossed": 0,
               "grid": {str(pct): {"pool_ok": 0, "net_ok": 0} for pct in feed.GRID}}
        for name in feed.PAIRS
    }
    previous = {}
    last_end = None
    hb_lock = 0
    for row in rows:
        day, end = row["day"], row["end"]
        feed.require(day < end and (last_end is None or day == last_end), "Связь дат")
        last_end = end
        books, pairs = row["books"], row["pairs"]
        cash = {k: _flow(books[k]) for k in feed.BOOKS}
        for name in feed.PAIRS:
            a, b = (books[k] for k in name)
            pair = pairs[name]
            _signal(a, b, pair, previous.get(name))
            report = result[name]
            report["n"] += 1
            report["crossed"] += pair["X"] > feed.EPS
            for pct in feed.GRID:
                rho = Fraction(pct, 100)
                pool = payment(pair["gross_p"], pair["gross_s"], pair["C"], rho)
                lock = payment(pair["P"], pair["S"], pair["C"], rho)
                net = payment(pair["P"], pair["S"], pair["C"] + pair["K"], rho)
                gaps = feed.gaps(a, b, pair, rho)
                feed.require(all(
                    -item.after_purchase == gaps[mode]
                    for mode, item in (("POOL", pool), ("LOCK", lock), ("NET", net))
                ), "Сверка допуска")
                count = report["grid"][str(pct)]
                count["pool_ok"] += pool.funded
                count["net_ok"] += net.funded
                if name == "HB" and pct == 0:
                    hb_lock += lock.funded

        observed = row["close"]
        for name in feed.PAIRS:
            a, b = name
            previous[name] = _close(pairs[name], cash[a], cash[b], observed[a], observed[b])

    feed.require(bool(previous), "Пустой календарь")
    for name in feed.PAIRS:
        result[name].update(terminal_status(previous[name]))
    return result, hb_lock


def ledger(rows):
    """Публичные счетчики допуска и два признака сравнения капитала"""
    return evaluate(rows)[0]
