"""Оборот на тех же количествах и точные непрерывные границы"""

from dataclasses import dataclass
from fractions import Fraction

from .inputs import CENT, EXECUTIONS, FEES, MODELS, SCOPE, SIGNALS, START, check


PAIRS = (("H", "M"), ("B", "M"))
ACTIONS = ("FULL_SALE", "PARTIAL_SALE", "BUY")


@dataclass(frozen=True)
class Package:
    signal: str
    execution: str
    units: int
    reserve_units: int
    prior_units: int
    before3: int
    signal_nav3: int
    signal_cash3: int

    @property
    def nominal(self):
        return CENT * self.units

    @property
    def funding_cap(self):
        return Fraction(self.signal_cash3 + 3 * self.prior_units - CENT * self.reserve_units,
                        self.prior_units + self.reserve_units)

    def before(self, fee):
        return self.before3 + (3 - fee) * self.prior_units

    def turnover(self, fee):
        return Fraction(self.nominal, self.before(fee))

    def turnover_signal(self, fee):
        return Fraction(self.nominal, self.signal_nav3 + (3 - fee) * self.prior_units)


def build_packages(days, trades):
    packages = {}
    for model in MODELS:
        prior = 0
        book = []
        for signal, execution in zip(SIGNALS, EXECUTIONS, strict=True):
            fills = trades[model, execution]
            units = sum(fill.units for fill in fills)
            reserve = sum(fill.shares * fill.limit for fill in fills if fill.shares > 0)
            state = days[model, signal]
            before3 = days[model, execution].nav + 3 * units
            package = Package(signal, execution, units, reserve, prior, before3, state.nav, state.cash)
            check(package.before(50) > 0 and state.nav - 47 * prior > 0 and reserve > 0,
                  f"некорректная база оборота {model} {execution}")
            book.append(package)
            prior += units
        check(book[0].before3 == START and all(package.funding_cap >= 3 for package in book),
              f"исходный пакет расходится с денежным допуском {model}")
        packages[model] = tuple(book)
    return packages


def status(book, fee, date=None, *, include_signal=True):
    for package in book:
        considered = date is None or package.signal < date or (include_signal and package.signal == date)
        if considered and fee > package.funding_cap:
            return "PRO_FORMA", package.signal
    return "FIXED", None


def turnover_rows(packages, trades):
    rows, breakdown = [], []
    for model in MODELS:
        book = packages[model]
        for fee in FEES:
            current = tuple(p.turnover(fee) for p in book)
            constant = tuple(Fraction(p.nominal, START) for p in book)
            signal = tuple(p.turnover_signal(fee) for p in book)
            state, failed = status(book, fee)
            key = dict(scope=SCOPE, model=model, fee_bp=fee)
            rows.append(dict(
                **key, first=current[0], second=current[1], total=sum(current), status=state,
                first_before_micro=book[0].before(fee), second_before_micro=book[1].before(fee),
                first_100k=constant[0], second_100k=constant[1], total_100k=sum(constant),
                first_signal=signal[0], second_signal=signal[1], total_signal=sum(signal),
                first_delta_vs_100k=current[0] - constant[0], second_delta_vs_100k=current[1] - constant[1],
                first_delta_vs_signal=current[0] - signal[0], second_delta_vs_signal=current[1] - signal[1],
                first_reserve_cap_bp=book[0].funding_cap, second_reserve_cap_bp=book[1].funding_cap,
                first_failed_signal=failed,
            ))
            for action in ACTIONS:
                fills = [t for t in trades[model, EXECUTIONS[1]] if t.action == action]
                nominal = CENT * sum(t.units for t in fills)
                breakdown.append(dict(
                    **key, execution=EXECUTIONS[1], action=action, fills=len(fills), nominal_micro=nominal,
                    share_of_packet=Fraction(nominal, book[1].nominal),
                    turnover_contribution=Fraction(nominal, book[1].before(fee)), status=state,
                ))
    return rows, breakdown


def polynomial_bounds(poly, lo, hi):
    a, b, c = poly
    points = [lo, hi]
    if c:
        vertex = -Fraction(b, 2 * c)
        if lo < vertex < hi:
            points.append(vertex)
    values = [(a + x * (b + x * c), x) for x in points]
    return min(values), max(values, key=lambda item: (item[0], -item[1]))


def derivative_numerator(left, right, metric):
    """Коэффициенты числителя производной при положительном знаменателе"""
    pair = (left, right)
    weights = tuple(book[1].nominal * book[1].prior_units for book in pair)
    terms = []
    for first, second in pair:
        intercept, slope = second.before(0), -second.prior_units
        square = (intercept ** 2, 2 * intercept * slope, slope ** 2)
        if metric == "GAP":
            terms.append(square)
        else:
            base = first.turnover(0)
            terms.append(tuple(base * term + second.nominal * level
                               for term, level in zip(square, (intercept, slope, 0), strict=True)))
    return tuple(weights[0] * b - weights[1] * a for a, b in zip(*terms, strict=True))


def pair_value(left, right, metric, fee):
    a, b = (sum(package.turnover(fee) for package in book) for book in (left, right))
    return a - b if metric == "GAP" else a / b


def continuous_rows(packages):
    output, proof = [], []
    for first, second in PAIRS:
        left, right = packages[first], packages[second]
        cap = min(*(p.funding_cap for p in (*left, *right)), Fraction(50))
        pair = first + "-" + second
        for metric in ("GAP", "RATIO"):
            polynomial = derivative_numerator(left, right, metric)
            (floor, at_floor), (roof, at_roof) = polynomial_bounds(polynomial, Fraction(0), Fraction(50))
            check(floor > 0 or roof < 0, f"требуется разбор внутренних стационарных точек {pair} {metric}")
            direction = "INCREASING" if floor > 0 else "DECREASING"
            proof.append(dict(
                scope=SCOPE, pair=pair, metric=metric, fee_bp=at_floor, c0=polynomial[0], c1=polynomial[1],
                c2=polynomial[2], derivative_num_min=floor, derivative_num_max=roof, max_at_fee_bp=at_roof,
                direction=direction,
            ))
            for domain, end in (("PROTOCOL", Fraction(50)), ("FUNDED_PREFIX", cap)):
                endpoints = [(pair_value(left, right, metric, fee), fee) for fee in (Fraction(0), end)]
                (low, low_fee), (high, high_fee) = sorted(endpoints)
                reference = 0 if metric == "GAP" else 1
                equality = "NONE" if high < reference or low > reference else "ATTAINED"
                output.append(dict(
                    scope=SCOPE, pair=pair, metric=metric, domain=domain, lower_fee_bp=0, upper_fee_bp=end,
                    min_value=low, min_at_fee_bp=low_fee, max_value=high, max_at_fee_bp=high_fee,
                    change=high - low, direction=direction, crossover=equality, funded_upper_fee_bp=cap,
                    status_at_max="FIXED" if high_fee <= cap else "PRO_FORMA",
                ))
    return output, proof
