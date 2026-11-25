"""Независимая сверка календарного контроля на искусственных данных."""

from decimal import Decimal as D, ROUND_HALF_UP
from fractions import Fraction as F
import json
from math import isclose, sqrt
from pathlib import Path
import sys

import numpy as np


HERE = Path(__file__).resolve().parent
for candidate in (HERE, HERE.parent, HERE.parent / 'calendar'):
    if (candidate / 'calendar_experiment.py').is_file():
        sys.path.insert(0, str(candidate))
        break
else:
    raise RuntimeError('Рядом должен быть calendar_experiment.py')

from calendar_experiment import Game, PROTOCOL, calendar_candidates, distance, ledger
from goal_game import Outcome


def check_schedule_set(plan):
    months = plan['months']
    remaining = [D(months - 1 - index) / (months - 1) for index in range(months)]
    expected = set()
    for start in range(7):
        for end in range(start + 1):
            for switch in plan['calendar_step_months']:
                expected.add(tuple(start if index < switch else end for index in range(months)))
            for power in plan['calendar_curve_powers']:
                curve = [D(end) + (start - end) * (x.sqrt() if power == .5 else x**int(power)) for x in remaining]
                expected.add(tuple(int(x.to_integral_value(rounding=ROUND_HALF_UP)) for x in curve))
    assert calendar_candidates(7, plan).keys() == expected
    assert len(expected) == 289 and all(tuple(sorted(q, reverse=True)) == q for q in expected)


def check_matching(plan):
    base = {'mean_exposure_pct': 18., 'drawdown_p95_pct': 19., 'annual_exposure_pct': [15., 20., 20., 20., 15.]}
    control = {'mean_exposure_pct': 20., 'drawdown_p95_pct': 20., 'annual_exposure_pct': [20., 25., 20., 20., 15.]}
    exactly = distance(control, base, plan)
    assert exactly['passes_risk_gate'] and exactly['passes_annual_profile_gate']
    assert isclose(exactly['annual_exposure_rms_gap_pp'], sqrt(10))
    for field in ('mean_exposure_pct', 'drawdown_p95_pct'):
        assert not distance({**control, field: control[field] + 1e-8}, base, plan)['passes_risk_gate']
    assert not distance(control, {**base, 'drawdown_p95_pct': 19. - 1e-8}, plan)['passes_risk_gate']
    solely_profile = {**control, 'annual_exposure_pct': [21., 24., 20., 20., 15.]}
    status = distance(solely_profile, base, plan)
    assert status['passes_risk_gate'] and not status['passes_annual_profile_gate']


def check_three_month_ledger():
    small = {'initial_real_usd': 100., 'max_target_stock_usd': 60, 'goal_real_usd': 109,
             'fee_per_side': 0., 'monthly_real_contribution_usd': 0., 'miss_budget': 2}
    game = Game(1, 100, 0, 10, 0, 7, 0, 0, ((Outcome('x', 1, 0, 100),),))
    rows = [(np.zeros(2, dtype=int), np.array(r), np.zeros(2, dtype=bool))
            for r in ([.5, -.5], [.1, .1], [0., 0.])]
    enter = np.full((1, 3, 7, 170), 4, dtype=int)
    hold_at_proxy = np.zeros_like(enter)
    for level in range(game.levels):
        hold_at_proxy[:, :, level, 100] = level
    policy = [enter, hold_at_proxy, np.zeros_like(enter)]
    genuine = ledger(game, small, rows, True, policy=policy, capture_profile=True)
    masked = ledger(game, small, rows, True, policy=policy, capture_profile=True,
                    wealth_reference=genuine['pretrade_median_wealth'])
    calendar = ledger(game, small, rows, True, calendar_units=(4, 4, 0), capture_profile=True)

    # Настоящий NAV приводит к продаже, медиана сохраняет реальные лоты, календарь возвращает квоту 40
    expects = [
        (genuine, (120, 80), [100, 100, 100], (F(2, 5), 0, 0), (F(18, 5), F(13, 5))),
        (masked, (126, 82), [100, 100, 104], (F(2, 5), F(3, 8), 0),
         (4 * (F(2, 5) + F(66, 126)), 4 * (F(2, 5) + F(22, 82)))),
        (calendar, (124, 84), [], (F(2, 5), F(5, 12), 0),
         (4 * (F(2, 5) + F(20, 120) + F(44, 124)), 4 * (F(2, 5) + F(1, 4) + F(44, 84)))),
    ]
    for book, terminal, medians, exposure, turnover in expects:
        for field, value in (('terminal', terminal), ('pretrade_median_wealth', medians),
                             ('monthly_exposure', exposure), ('annual_turnover', turnover)):
            np.testing.assert_allclose(book[field], list(map(float, value)), rtol=0, atol=1e-12)


if __name__ == '__main__':
    study = json.loads(PROTOCOL.read_text())
    check_schedule_set(study)
    check_matching(study)
    check_three_month_ledger()
    print('289 расписаний, границы сопоставимости и три варианта книги проверены')
