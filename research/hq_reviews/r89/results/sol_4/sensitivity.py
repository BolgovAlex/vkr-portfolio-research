"""Порядок двух условных доходностей при комиссии и относительном сдвиге"""

from dataclasses import dataclass
from fractions import Fraction

ZERO = Fraction(0)
FEE = Fraction(3, 10_000)
COMMON = "COMMON"
ONE_SIDE = "ONE_SIDE"
NO_COST = "NO_COST"


def side(gap: Fraction) -> str:
    if gap > 0:
        return "I"
    return "J" if gap < 0 else "TIE"


def model(delta: Fraction) -> str:
    if delta > 0:
        return "H"
    return "B" if delta < 0 else "TIE"


def brier(p: Fraction, winner: str) -> Fraction:
    i_win, j_win = (1 - p) ** 2, p ** 2
    if winner == "I":
        return i_win
    if winner == "J":
        return j_win
    if winner == "TIE":
        return (i_win + j_win) / 2
    raise ValueError(f"Исход пары недоступен: {winner}")


@dataclass(frozen=True)
class Terms:
    mark: Fraction
    right: Fraction

    @property
    def initial(self) -> Fraction:
        return self.mark + self.right

    def gross(self, shift: Fraction) -> Fraction:
        if not 0 <= shift < 1:
            raise ValueError("Сдвиг должен лежать в [0, 1)")
        return (self.mark * (1 - shift) + self.right) / (1 + shift)


@dataclass(frozen=True)
class Asset:
    entry_cents: Fraction
    exit_cents: Fraction
    rights_usd: Fraction

    def __post_init__(self):
        if self.entry_cents <= 0 or self.exit_cents <= 0 or self.rights_usd < 0:
            raise ValueError("Положительные цены и неотрицательное право обязательны")

    def terms(self, fee: Fraction) -> Terms:
        if not 0 <= fee < 1:
            raise ValueError("Ставка комиссии должна лежать в [0, 1)")
        base = self.entry_cents * (1 + fee)
        return Terms(self.exit_cents * (1 - fee) / base, 100 * self.rights_usd / base)


@dataclass(frozen=True)
class Root:
    shift: Fraction | None
    reason: str


def _root(intercept: Fraction, slope: Fraction) -> Root:
    if slope == 0:
        return Root(ZERO, "ALL_EQUAL") if intercept == 0 else Root(None, "CONSTANT_SIGN")
    root = intercept / slope
    if root < 0:
        return Root(None, "BEFORE_DOMAIN")
    if root == 1:
        return Root(None, "EXCLUDED_ONE")
    if root > 1:
        return Root(None, "ABOVE_DOMAIN")
    return Root(root, "EQUALITY_AT_ZERO" if root == 0 else "CROSS")


@dataclass(frozen=True)
class Pair:
    i: Terms
    j: Terms

    @property
    def gap_at_zero(self) -> Fraction:
        return self.i.initial - self.j.initial

    def gap(self, mode: str, shift: Fraction) -> Fraction:
        if mode == COMMON:
            return self.i.gross(shift) - self.j.gross(shift)
        if mode != ONE_SIDE or not 0 <= shift < 1:
            raise ValueError("Требуется режим сдвига в [0, 1)")
        if self.gap_at_zero > 0:
            return self.i.gross(shift) - self.j.initial
        if self.gap_at_zero < 0:
            return self.i.initial - self.j.gross(shift)
        return ZERO

    def threshold(self, mode: str) -> Root:
        gap = self.gap_at_zero
        if mode == COMMON:
            return _root(gap, self.i.mark - self.j.mark)
        if mode != ONE_SIDE:
            raise ValueError(f"Неизвестный режим: {mode}")
        if gap == 0:
            return Root(None, "NO_STRICT_WINNER")
        leader, runner = (self.i, self.j) if gap > 0 else (self.j, self.i)
        return _root(abs(gap), leader.mark + runner.initial)

    def witness(self, mode: str, root: Root) -> tuple[Fraction | None, Fraction, Fraction]:
        """Проба не дальше одного б.п. по обе стороны внутреннего корня"""

        if root.shift is None:
            raise ValueError("Проба требует допустимый корень")
        s = root.shift
        step = min(Fraction(1, 10_000), (1 - s) / 2)
        if s > 0:
            step = min(step, s / 2)
        return (s - step if s > 0 else None, s, s + step)
