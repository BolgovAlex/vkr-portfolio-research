"""Два обособленных чтения. Сначала полный контроль, затем один опыт"""

from dataclasses import dataclass, field
from math import fsum, isfinite
from itertools import pairwise

from r132 import feed
from r131.results.sol_1.api import solve, SolveError
from r131.results.sol_2.api import advance, align

from .api import Budget, GAP, TOL, decide, matrices

ENDPOINTS = ("2019-06-28", "2021-12-31")
START = 100000.0
UNKNOWN = "UNKNOWN"


def require(condition, label):
    if not condition:
        raise ValueError(label)


@dataclass
class Account:
    positions: dict = field(default_factory=dict)
    nav: float = START
    status: str = "STRICT"
    rows: list = field(default_factory=list)
    stop: dict = field(default_factory=dict)

    def close(self, job, x, returns, row):
        point = advance(job, self.nav, self.positions, x, returns)
        m = point["multiplier"]
        check = [w * (1 + (0.0 if r is None else r)) / m
                 for w, r in zip(x, returns, strict=True)]
        drift = max((abs(point["positions"][key] - z)
                     for key, z in zip(job["keys"], check, strict=True)), default=0.0)
        error = abs(point["cash"] / point["nav"] + fsum(check) - 1)
        require(max(error, drift) <= TOL, "CARRY")
        if point["missing_weight"] > 0:
            self.status = "FLAT"
        row.update(nav=point["nav"], fees=self.nav * point["fee"],
                   turnover=point["turnover"], missing=point["missing_weight"],
                   status=self.status, balance=max(error, drift), invested=fsum(x))
        self.rows.append(row)
        self.nav, self.positions = point["nav"], point["positions"]


@dataclass
class Run:
    books: dict = field(default_factory=lambda: {b: Account() for b in feed.BOOKS})
    budget: Budget = field(default_factory=Budget)
    diagnostics: list = field(default_factory=list)
    measures: list = field(default_factory=list)
    coverage: list = field(default_factory=list)
    gaps: dict = field(default_factory=lambda: {b: [] for b in feed.BOOKS[:3]})

    def failure(self, book, day, reason, gap=None):
        account = self.books[book]
        account.status = "STOP"
        account.stop = dict(book=book, day=day, reason=reason,
                            gap=gap if gap is not None and isfinite(gap) else UNKNOWN)

    def stops(self):
        return [v.stop for v in self.books.values() if v.stop]


def control_error(job, account, order, c, e, book):
    """Проверить также оборот и возврат от долей после затрат к x"""
    x = order["x"]
    turnover = fsum([e] + [abs(a - b) for a, b in zip(x, c, strict=True)])
    a = 1 - feed.FEE * turnover
    rebuilt = [z / (1 - order["fee"]) * a for z in x]
    if book == "E":
        rebuilt = feed.equal(len(c), c, e)
    error = max(abs(order["exit"] - e), abs(order["turnover"] - turnover),
                abs(order["fee"] - (1 - a)),
                max((abs(u-v) for u, v in zip(rebuilt, x, strict=True)), default=0.0))
    relative = abs(account.nav / order["nav"] - 1)
    require(account.status == order["prior"] and relative <= 1e-9, "PRIOR")
    require(error <= TOL, "CONTROL_WEIGHTS")
    return relative, error


def choose(job, orders, nodes, run, alternative, solver):
    day, end = job["day"], job["end"]
    ready = job["ready"]
    matrix = {}
    if alternative and ready:
        try:
            matrix, measures = matrices(job, nodes)
            run.measures.append((day, end, measures))
        except ValueError:
            for book in feed.BOOKS[:3]:
                if not run.books[book].stop:
                    run.failure(book, day, "MATRIX")
    choices = {}
    for book, account in run.books.items():
        if account.stop:
            continue
        order = orders[book]
        controlled = not alternative or book == "E"
        fitted = ready and book != "E"
        row = dict(day=day, end=end, ready=ready, prior=account.status,
                   targets=len(job["keys"]), gap=0.0, iterations=0)
        try:
            if controlled:
                c, e = align(job, account.positions)
                row["nav_error"], row["weight_error"] = control_error(
                    job, account, order, c, e, book)
                x, gap, iterations = order["x"], order["gap"] if fitted else 0.0, 0
            else:
                x, gap, iterations = decide(job, book, account.positions, matrix,
                                            run.budget, solver)
            if fitted:
                require(isfinite(gap), "NONFINITE_GAP")
                run.gaps[book].append(gap)
                if not 0 <= gap <= GAP:
                    run.failure(book, day, "GAP", gap)
                    continue
            delta = [abs(a - b) for a, b in zip(x, order["x"], strict=True)]
            row.update(changed=sum(v > TOL for v in delta), l1=fsum(delta),
                       gap=gap, iterations=iterations)
            choices[book] = x, row
        except SolveError as err:
            run.failure(book, day, err.reason, err.gap)
        except (ValueError, ArithmeticError, RuntimeError) as err:
            code = str(err) if str(err) in ("PRIOR", "CONTROL_WEIGHTS", "CALL_LIMIT") else "DECISION"
            run.failure(book, day, code)
    return choices


def traverse(records, outcomes, calendar, *, alternative, solver=solve, budget=None):
    run = Run(budget=budget if budget is not None else Budget())
    for (day, end), (job, orders, nodes) in zip(pairwise(calendar), records, strict=True):
        require((day, end) == (job["day"], job["end"]), "SIGNAL_DATE")
        choices = choose(job, orders, nodes, run, alternative, solver)
        # Только теперь можно запросить следующее закрытие
        outcome = next(outcomes, None)
        require(outcome is not None, "OUTCOME_MISSING")
        returns = feed.actual(job, outcome)
        run.coverage.append((job["ready"], len(returns), returns.count(None)))
        for book, account in run.books.items():
            prior = account.status
            changed, missing, certificate = UNKNOWN, UNKNOWN, "SKIP"
            if book in choices:
                x, row = choices[book]
                changed = row["changed"]
                certificate = "PASS" if job["ready"] and book != "E" else "NA"
                try:
                    account.close(job, x, returns, row)
                    missing = int(row["missing"] > 0)
                except (ValueError, ArithmeticError):
                    run.failure(book, day, "ADVANCE", row["gap"])
            if account.stop.get("day") == day:
                certificate = "STOP"
            run.diagnostics.append(dict(day=day, end=end, book=book, ready=int(job["ready"]),
                                        prior=prior, status=account.status, certificate=certificate,
                                        targets=len(job["keys"]), changed=changed,
                                        unknown=returns.count(None), substituted=missing))
    require(next(outcomes, None) is None, "OUTCOME_COUNT")
    return run
