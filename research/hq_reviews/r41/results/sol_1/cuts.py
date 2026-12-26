"""Нижняя и верхняя границы раздельного сокращения покупок"""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from research.hq_reviews.r39.results.sol_1.execution import ISSUE_CAP, Account
from research.hq_reviews.r40.results.sol_1.frontier import Check, PartialFills


@dataclass(frozen=True)
class Restoration:
    required: Fraction
    recovered: Fraction
    removed: dict[str, int]
    marginal: str | None

    @property
    def enough(self):
        return self.recovered >= self.required

    def one_fewer(self):
        if not self.enough or self.marginal is None:
            return None
        previous = self.removed.copy()
        previous[self.marginal] -= 1
        return previous


@dataclass(frozen=True)
class CutResult:
    status: str
    forced_removed: int
    lower: int | None
    upper: int | None
    initial_watch_slack: Fraction
    watch_slack: Fraction
    loss_per_share: dict[str, Fraction]
    proof: Restoration
    tested: Check


def restore_nav(available: dict[str, int], loss_per_share: dict[str, Fraction],
                required: Fraction) -> Restoration:
    """Максимальное восстановление при заданном числе снятий дает префикс потерь"""
    removed = {}
    marginal = None
    recovered = Fraction()
    for sid in sorted(available, key=lambda sid: (-loss_per_share[sid], sid)):
        loss = loss_per_share[sid]
        if recovered >= required or loss <= 0:
            break
        count = min(available[sid], ceil((required - recovered) / loss))
        removed[sid] = count
        recovered += count * loss
        marginal = sid
    return Restoration(required, recovered, removed, marginal)


def watched_slack(problem: PartialFills, package: dict[str, int], security_id: str) -> Fraction:
    """Минимум 10% по заданному выпуску в режиме SOLD"""
    account = problem.account
    start = ISSUE_CAP * account.nav - account.holdings[security_id].value
    for sid, signed in package.items():
        effect = problem.effects[sid]
        step = ISSUE_CAP * effect.nav - (effect.equity if sid == security_id else 0)
        if signed < 0:
            start += -signed * step
        elif signed > 0:
            start += signed * min(Fraction(), step)
    return start


def cut_case(account: Account, changes: dict[str, int], security_id: str, retained: int) -> CutResult:
    """Ограничение на сокращение одной исходной покупки в одну акцию"""
    if type(retained) is not int or retained not in (0, 1) or changes.get(security_id) != 1:
        raise ValueError("Разбор требует исходную покупку в одну акцию и остаток 0 или 1")
    original = PartialFills(account, changes, "LIMIT", "SOLD")
    start = changes | {security_id: retained}
    available = {sid: qty for sid, qty in start.items() if qty > 0 and sid != security_id}
    losses = {sid: max(Fraction(), -original.effects[sid].nav) for sid in available}
    slack = watched_slack(original, start, security_id)
    proof = restore_nav(available, losses, max(Fraction(), -slack / ISSUE_CAP))
    forced = 1 - retained
    lower = None
    if proof.enough:
        lower = forced + sum(proof.removed.values())
        candidate = start | {sid: start[sid] - qty for sid, qty in proof.removed.items()}
        check = PartialFills(account, candidate, "LIMIT", "SOLD").at(Fraction(1))
        if check.passes and check.reserve <= account.settled:
            return CutResult("PASS", forced, lower, lower, slack,
                             watched_slack(original, candidate, security_id), losses, proof, check)

    # Это наименьшее множество исполнений при закрепленном остатке спорной строки
    smallest = start | dict.fromkeys(available, 0)
    check = PartialFills(account, smallest, "LIMIT", "SOLD").at(Fraction(1))
    minimum_slack = watched_slack(original, smallest, security_id)
    if check.passes and check.reserve <= account.settled:
        if lower is None:
            raise ArithmeticError("Граница восстановления NAV расходится с денежной проверкой")
        return CutResult("UNKNOWN", forced, lower, forced + sum(available.values()),
                         slack, minimum_slack, losses, proof, check)
    return CutResult("STOP", forced, lower, None, slack, minimum_slack, losses, proof, check)
