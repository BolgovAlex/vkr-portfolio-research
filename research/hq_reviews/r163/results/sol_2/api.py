"""Денежный учет R163 между покупкой, зачислением и следующей отметкой"""

from dataclasses import dataclass
from math import fsum, isclose, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r163 import feed

USD_EPS = feed.START * feed.EPS
MODES = ("base", "low")
CALENDAR = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))


@dataclass(frozen=True, slots=True)
class State:
    cash: float
    stock: float
    outside: float

    @property
    def invested(self):
        return fsum((self.cash, self.stock))

    @property
    def nav(self):
        return fsum((self.cash, self.stock, self.outside))


@dataclass(frozen=True, slots=True)
class Pending:
    cash: float
    stock: float
    outside: float
    claim: float
    used: float
    invested: float

    @property
    def available(self):
        return fsum((self.cash, self.outside))

    @property
    def nav(self):
        return fsum((self.cash, self.outside, self.stock, self.claim))


@dataclass(frozen=True, slots=True)
class Completed:
    nav: float
    dd: float
    invested_dd: float


def start(u):
    feed.require(u in feed.GRID, "Доля вложения")
    invested = feed.START * u / 100
    return State(invested, 0.0, feed.START - invested)


def pay(state, cash_share, weight, point, rho):
    """Требуемые временные деньги и проводка, либо отказ до сделки"""
    a, q, sale = (point[k] for k in ("A", "payment", "proceeds"))
    feed.require(rho in feed.GRID and 0 < a <= 1 and 0 <= weight <= 1
                 and -feed.EPS <= cash_share <= 1 + feed.EPS
                 and all(isfinite(x) and x >= 0
                         for x in (state.cash, state.stock, state.outside, q, sale)),
                 "Вход оплаты")
    feed.require(abs(fsum((cash_share, sale, -q)) - a * (1 - weight)) <= 1e-12,
                 "Денежный баланс пакета")
    value = state.invested
    cash = value * cash_share
    feed.require(abs(state.cash - cash) <= USD_EPS, "Касса на входе")
    rho = rho / 100
    receipt = rho * sale * value
    claim = (1 - rho) * sale * value
    after = fsum((cash, receipt, -value * q))
    need = max(0.0, -after)
    if need > state.outside + USD_EPS:
        return need, None

    # Отклонение в пределах денежного допуска оставляем в проверке баланса
    used = min(need, state.outside)
    remaining = state.outside - used
    marked = value * a
    pending = Pending(max(0.0, after), marked * weight, remaining, claim, used, marked)
    feed.require(used <= claim + USD_EPS
                 and abs(pending.nav - fsum((marked, state.outside))) <= USD_EPS,
                 "Капитал между оплатой и расчетом")
    return need, pending


def settle(pending, growth):
    """Зачислить весь остаток продажи, восстановить деньги и закрыть месяц"""
    feed.require(isfinite(growth) and growth > 0, "Исход месяца")
    account_cash = fsum((pending.cash, pending.claim, -pending.used))
    expected_cash = pending.invested - pending.stock
    feed.require(abs(account_cash - expected_cash) <= USD_EPS,
                 "Баланс после зачисления")
    stock_close = pending.invested * growth - expected_cash
    feed.require(isfinite(stock_close) and stock_close >= -USD_EPS,
                 "Отметка акций после зачисления")
    outside = fsum((pending.outside, pending.used))
    return State(expected_cash, max(0.0, stock_close), outside)


def follow(steps, fee, rho, u):
    """Пройти ровно до первого отказа, доходность читать после оплаты"""
    state = start(u)
    contribution = state.invested
    outside = state.outside
    peak, invested_peak = state.nav, 1.0
    dd = invested_dd = 0.0
    for v, entry, price in steps:
        point = entry["points"][fee, price]
        _, pending = pay(state, entry["cash"], entry["weight"], point, rho)
        need = v * max(feed.demand(entry, fee, price, rho), 0.0)
        feed.require((pending is not None) == feed.funded(need, u),
                     "Расхождение условия оплаты")
        if pending is None:
            return None

        g = entry["G"]
        state = settle(pending, g)
        invested = v * point["A"] * g
        expected = fsum((outside, contribution * invested))
        feed.require(isclose(state.nav, expected, rel_tol=1e-9, abs_tol=0.0)
                     and abs(state.outside - outside) <= USD_EPS,
                     "Связь счета владельца с путем вложенной части")
        peak = max(peak, state.nav)
        invested_peak = max(invested_peak, invested)
        dd = max(dd, 1 - state.nav / peak)
        invested_dd = max(invested_dd, 1 - invested / invested_peak)
    feed.require(dd <= invested_dd + feed.EPS, "Сопоставление просадок")
    return Completed(state.nav, dd, invested_dd)


def _risk(h, m):
    if h is None or m is None:
        return "STOP"
    return "PASS" if h.dd - m.dd <= 0.05 + feed.EPS else "FAIL"


def evaluate(rows):
    """Статусы финансирования, статусы разрыва просадок и счетчики"""
    rows = tuple(rows)
    feed.require(tuple((r["day"], r["end"]) for r in rows) == CALENDAR,
                 "Календарь R163")
    result, risk = {}, {}
    paid = stopped = reduced = paid_below_full = 0
    for fee in feed.FEES:
        paths = {"base": (), "low": feed.hm_dates(rows, fee)}
        completed = {b: {} for b in feed.BOOKS}
        for b in feed.BOOKS:
            for rho in feed.GRID:
                completed[b][str(rho)] = paths_for_rho = {}
                for name, dates in paths.items():
                    checks = [
                        follow(feed.steps(rows, b, fee, dates), fee, rho, u)
                        for u in feed.GRID
                    ]
                    paths_for_rho[name] = checks
                    for u, check in zip(feed.GRID, checks, strict=True):
                        if check is None:
                            stopped += 1
                        else:
                            paid += 1
                            if u < 100:
                                paid_below_full += 1
                                reduced += check.dd + feed.EPS < check.invested_dd
        result[str(fee)] = {
            b: {rho: {name: [check is not None for check in checks]
                      for name, checks in modes.items()}
                for rho, modes in completed[b].items()}
            for b in feed.BOOKS
        }
        risk[str(fee)] = {
            str(rho): {
                name: [_risk(h, m) for h, m in zip(completed["H"][str(rho)][name],
                                                  completed["M"][str(rho)][name],
                                                  strict=True)]
                for name in MODES
            }
            for rho in feed.GRID
        }
    counts = dict(paid=paid, stopped=stopped, paid_below_full=paid_below_full,
                  reduced_drawdown=reduced)
    return result, risk, counts


def ledger(rows):
    """Проверка двух конкретных путей на сетках вложения и зачета выручки"""
    return evaluate(rows)[0]
