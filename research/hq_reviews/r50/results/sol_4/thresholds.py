"""Точные пороги смены порядка при фиксированных исполнениях"""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from .inputs import PAIRS, PERIODS, SCOPE


MICRO_USD_PER_CENT = 10_000
BASIS_POINTS_PER_UNIT = 10_000
TURNOVER_CHARGES_BP = (0, 1, 10, 50)

BOUNDARY_FIELDS = (
    'sign_at_zero', 'threshold_status', 'threshold', 'sign_below_threshold', 'sign_above_threshold',
)
THRESHOLD_FIELDS = (
    'period', 'pair', 'surcharge', 'initial_return_gap', 'cost_gap_per_unit', *BOUNDARY_FIELDS, 'scope',
)
REGION_FIELDS = (
    'period', 'pair', 'initial_return_gap', 'turnover_gap_per_bp', 'share_gap_per_cent',
    'left_terminal_ratio', 'left_turnover_per_bp', 'left_shares_per_cent',
    'right_terminal_ratio', 'right_turnover_per_bp', 'right_shares_per_cent', 'scope',
)
SLICE_FIELDS = (
    'period', 'pair', 'turnover_fee_bp', 'return_gap_at_zero_share_fee',
    'return_gap_at_zero_share_fee_pp', 'log_gap_at_zero_share_fee_bp',
    'both_nav_positive_at_zero_share_fee', 'share_gap_per_cent', *BOUNDARY_FIELDS, 'scope',
)


@dataclass(frozen=True)
class Exposure:
    terminal_ratio: Fraction
    turnover_per_bp: Fraction
    shares_per_cent: Fraction


def _fraction_text(value: Fraction) -> str:
    return f'{value.numerator}/{value.denominator}'


def _sign(value: Fraction) -> int:
    return (value > 0) - (value < 0)


def _axis_boundary(left: Fraction, right: Fraction, left_cost: Fraction, right_cost: Fraction):
    """Знак слева минус справа вдоль неотрицательной оси надбавки"""
    intercept = left - right
    coefficient = left_cost - right_cost
    result = {
        'sign_at_zero': _sign(intercept),
        'threshold_status': 'UNREACHABLE',
        'threshold': '',
        'sign_below_threshold': '',
        'sign_above_threshold': '',
    }
    if coefficient == 0:
        if intercept == 0:
            result['threshold_status'] = 'EQUALITY_ALL'
        return result

    threshold = intercept / coefficient
    if threshold < 0:
        return result
    equal_level = left - left_cost * threshold
    result.update(
        threshold_status='ATTAINED' if equal_level > 0 else 'NONPOSITIVE_NAV',
        threshold=_fraction_text(threshold),
        sign_below_threshold=_sign(coefficient) if threshold > 0 else '',
        sign_above_threshold=-_sign(coefficient),
    )
    return result


def _period_exposures(panel, shortfalls, start, end):
    exposures = {}
    for model in dict.fromkeys(model for pair in PAIRS for model in pair):
        start_nav = panel[model][start]['nav_micro']
        end_nav = panel[model][end]['nav_micro']
        if start_nav <= 0 or end_nav <= 0:
            raise ValueError(f'неположительный исходный NAV у {model} за шаги {start}-{end}')
        orders = [row for row in shortfalls if row['model'] == model and start < row['step'] <= end]
        turnover = sum(row['execution_notional_micro'] for row in orders)
        shares = sum(abs(row['signed_qty']) for row in orders)
        exposures[model] = Exposure(
            Fraction(end_nav, start_nav),
            Fraction(turnover, BASIS_POINTS_PER_UNIT * start_nav),
            Fraction(shares * MICRO_USD_PER_CENT, start_nav),
        )
    return exposures


def _display_gaps(left: Fraction, right: Fraction):
    """Округлять только представление, знак и пороги брать из дробей"""
    with localcontext() as ctx:
        ctx.prec = 50
        ctx.rounding = ROUND_HALF_EVEN
        change_pp = (left - right) * 100
        change_display = f'{Decimal(change_pp.numerator) / Decimal(change_pp.denominator):.6f}'
        if min(left, right) <= 0:
            return change_display, ''
        ratio = left / right
        log_gap = (Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln()
        return change_display, f'{log_gap * BASIS_POINTS_PER_UNIT:.6f}'


def analyze_thresholds(panel, shortfalls):
    """По каждой паре вернуть пороги, полуплоскости и четыре фиксированных среза"""
    thresholds, regions, slices = [], [], []
    for period, (start, end) in PERIODS.items():
        exposures = _period_exposures(panel, shortfalls, start, end)
        for left_model, right_model in PAIRS:
            left, right = exposures[left_model], exposures[right_model]
            key = {'period': period, 'pair': f'{left_model}-{right_model}', 'scope': SCOPE}
            intercept = left.terminal_ratio - right.terminal_ratio
            for kind, left_cost, right_cost in (
                ('TURNOVER_BP', left.turnover_per_bp, right.turnover_per_bp),
                ('SHARE_CENTS', left.shares_per_cent, right.shares_per_cent),
            ):
                thresholds.append({
                    **key, 'surcharge': kind, 'initial_return_gap': _fraction_text(intercept),
                    'cost_gap_per_unit': _fraction_text(left_cost - right_cost),
                    **_axis_boundary(left.terminal_ratio, right.terminal_ratio, left_cost, right_cost),
                })

            share_gap = _fraction_text(left.shares_per_cent - right.shares_per_cent)
            regions.append({
                **key, 'initial_return_gap': _fraction_text(intercept),
                'turnover_gap_per_bp': _fraction_text(left.turnover_per_bp - right.turnover_per_bp),
                'share_gap_per_cent': share_gap,
                'left_terminal_ratio': _fraction_text(left.terminal_ratio),
                'left_turnover_per_bp': _fraction_text(left.turnover_per_bp),
                'left_shares_per_cent': _fraction_text(left.shares_per_cent),
                'right_terminal_ratio': _fraction_text(right.terminal_ratio),
                'right_turnover_per_bp': _fraction_text(right.turnover_per_bp),
                'right_shares_per_cent': _fraction_text(right.shares_per_cent),
            })
            for fee_bp in TURNOVER_CHARGES_BP:
                left_net = left.terminal_ratio - fee_bp * left.turnover_per_bp
                right_net = right.terminal_ratio - fee_bp * right.turnover_per_bp
                change_pp, log_diff_bp = _display_gaps(left_net, right_net)
                slices.append({
                    **key, 'turnover_fee_bp': fee_bp,
                    'return_gap_at_zero_share_fee': _fraction_text(left_net - right_net),
                    'return_gap_at_zero_share_fee_pp': change_pp,
                    'log_gap_at_zero_share_fee_bp': log_diff_bp,
                    'both_nav_positive_at_zero_share_fee': int(min(left_net, right_net) > 0),
                    'share_gap_per_cent': share_gap,
                    **_axis_boundary(left_net, right_net, left.shares_per_cent, right.shares_per_cent),
                })
    return {
        'thresholds.csv': (THRESHOLD_FIELDS, thresholds),
        'joint_regions.csv': (REGION_FIELDS, regions),
        'joint_slices.csv': (SLICE_FIELDS, slices),
    }
