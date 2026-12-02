"""Независимый расчет границ допуска из конечных книг"""
from collections import Counter
from fractions import Fraction as F
from functools import lru_cache
import gzip
from hashlib import sha256
from itertools import pairwise, product
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BOOKS = HERE.parent.parent
MASSES = (F(1, 9), F(4, 9), F(4, 9))
CALS = ('2017-03-31', '2018-04-30', '2020-12-31')
CAPS = (0, 20, 40, 60, 80)
ALPHA = F(1, 100)


def clip(polygon, signed_slack):
    """Пересечь выпуклый многоугольник с одной замкнутой полуплоскостью"""
    clipped = []
    for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        a_slack, b_slack = signed_slack(*a), signed_slack(*b)
        if a_slack >= 0:
            clipped.append(a)
        if a_slack * b_slack < 0:
            t = a_slack / (a_slack - b_slack)
            clipped.append(tuple(x + t * (y - x) for x, y in zip(a, b, strict=True)))
    return clipped


@lru_cache(maxsize=None)
def rate_polygon(q, delta):
    # Исключаем r2 по условию общей массы и пересекаем единичный квадрат с четырьмя полуплоскостями
    poly = [(F(0), F(0)), (F(1), F(0)), (F(1), F(1)), (F(0), F(1))]
    conditions = (lambda x, y: 9*q - x - 4*y,
                  lambda x, y: 4 - 9*q + x + 4*y,
                  lambda x, y: delta + x - y,
                  lambda x, y: delta - x + y)
    for condition in conditions:
        poly = clip(poly, condition)
    assert poly
    return tuple((x, y, (9*q - x - 4*y) / 4) for x, y in set(poly))


def risk(indicators, rates, shares):
    total = F(0)
    for (base, first, second), mass, rate, share in zip(indicators, MASSES, rates, shares, strict=True):
        scenario_probs = (mass * (1 - rate), mass * rate * share, mass * rate * (1 - share))
        total += sum(p for p, crosses in zip(scenario_probs, (base, first, second), strict=True) if crosses)
    return total


@lru_cache(maxsize=None)
def candidate_risks(indicators, q, delta):
    # При фиксированных долях масок риск аффинен по r, при фиксированных ставках - по каждой доле
    # Отдельно проверяем все восемь сочетаний крайних весов, благоприятные и неблагоприятные
    values = set()
    for rates in rate_polygon(q, delta):
        midpoint = risk(indicators, rates, (F(1, 2),) * 3)
        for mask_sides in product((F(0), F(1)), repeat=3):
            endpoint = risk(indicators, rates, mask_sides)
            values.add((midpoint, endpoint))
    return frozenset(values)


def upper(values, eta):
    return max(a * (1 - eta) + b * eta for a, b in values)


def last_admitted(values):
    if any(a > ALPHA for a, b in values):
        return None
    crossings = [(ALPHA - a) / (b - a) for a, b in values if b > ALPHA]
    return min(crossings, default=F(1))


def book_indicators(dates, families):
    result = {}
    for family, members in families.items():
        assert len(members) == 2
        for method, haircut, cap, origin in product(
            ('kelly', 'markowitz'), (F(0), F(1, 5)), CAPS, CALS
        ):
            values = []
            for mode, raw in enumerate(sorted(dates[origin], key=lambda row: row['mode'])):
                assert raw['mode'] == mode and F(raw['market']['weight']) == MASSES[mode]
                outcomes = raw['results'][f'conservative/{method}/{cap}']
                flags = []
                for access in ('base', *members):
                    book = outcomes[access]
                    assert book['complete'] and book['marks'] == 253
                    loss = 100000 - F(book['nav_usd'])
                    assert loss == F(book['loss_usd'])
                    terminal_loss = loss + haircut * F(book['retained_equity_usd'])
                    flags.append(terminal_loss > 10000)
                values.append(tuple(flags))
            assert len(values) == 3
            result[method, haircut, family, cap, origin] = tuple(values)
    return result


def witness_check(cap, radius, by_date, q, delta):
    if radius is None:
        assert cap['binding_law'] is None
        return False
    endpoint_risk = max(upper(lines, radius) for _, lines in by_date.values())
    if endpoint_risk < ALPHA:
        assert cap['binding_law'] is None
        return False
    witness = cap['binding_law']
    assert witness is not None, ('missing witness at equality', cap)
    flags, _ = by_date[witness['calendar_origin']]
    rates = tuple(map(F, witness['family_rates']))
    shares = tuple(map(F, witness['conditional_first_mask_shares']))
    assert all(0 <= r <= 1 for r in rates) and abs(rates[0] - rates[1]) <= delta
    assert sum(m*r for m, r in zip(MASSES, rates, strict=True)) == q
    assert all((1-radius)/2 <= s <= (1+radius)/2 for s in shares)
    assert risk(flags, rates, shares) == ALPHA
    intercept, slope = F(witness['risk_intercept']), F(witness['risk_slope'])
    assert risk(flags, rates, (F(1, 2),) * 3) == intercept
    assert intercept + radius * slope == ALPHA
    assert (intercept, intercept + slope) in candidate_risks(flags, q, delta)
    return True


def main():
    protocol = json.loads((HERE/'protocol.json').read_bytes())
    raw_result = (HERE/'result.json').read_bytes()
    result = json.loads(raw_result)
    assert result['protocol_sha256'] == sha256((HERE/'protocol.json').read_bytes()).hexdigest()
    for name, digest in protocol['sha256_relative_to_annual_joint_caps'].items():
        assert sha256((BOOKS/name).read_bytes()).hexdigest() == digest
    dates = json.loads(gzip.decompress((BOOKS/'transfer/paths.json.gz').read_bytes()))
    dates['2020-12-31'] = json.loads(gzip.decompress((BOOKS/'paths.json.gz').read_bytes()))
    assert set(dates) == set(CALS)
    families = {'series': ('pair_12', 'pair_34'), 'separated': ('pair_13', 'pair_24')}
    source_families = json.loads((BOOKS/'protocol.json').read_bytes())['families']
    assert families == {key: tuple(value) for key, value in source_families.items()}
    flags = book_indicators(dates, families)
    previous = json.loads((HERE.parent/'within_sign/result.json').read_bytes())['risk_surfaces']
    q_grid = {'series': ['1/50','1/20','1/10','19/20','97/100','99/100'],
              'separated': ['1/100','3/200','1/50','1/40','1/20']}
    assert protocol['family_masses_q'] == q_grid
    expected = {(method, h, family, F(q), d)
                for family, qs in q_grid.items()
                for method, h, q, d in product(('kelly','markowitz'), (F(0),F(1,5)), qs,
                                                (F(0),F(9,200),F(9,80),F(1)))}
    seen = set()
    totals = Counter()
    boundary_counts = Counter()
    changed_by_method = Counter()
    for case in result['cases']:
        method, h, fam = case['method'], F(case['haircut']), case['family']
        q, delta = F(case['q']), F(case['delta'])
        key = (method, h, fam, q, delta)
        assert key in expected and key not in seen
        seen.add(key)
        assert [cap['cap_pct'] for cap in case['caps']] == list(CAPS)
        cap_rows = {}
        radii = {}
        for cap in case['caps']:
            pct = cap['cap_pct']
            by_date = {}
            rows_r28 = previous[f'{method}/haircut={h}/{fam}'][str(pct)]
            assert set(CALS) == {row['origin'] for row in rows_r28} and len(rows_r28) == len(CALS)
            for row in rows_r28:
                origin = row['origin']
                indicators = flags[method,h,fam,pct,origin]
                values = candidate_risks(indicators, q, delta)
                r28 = min(F(y['constant']) + q*F(y['q']) + delta*F(y['delta']) for y in row['planes'])
                assert upper(values, F(0)) == r28
                by_date[origin] = (indicators, values)
                totals['r28_calendar_risks'] += 1
            all_values = set().union(*(values for _, values in by_date.values()))
            radius = last_admitted(all_values)
            published = cap['maximum_passing_eta']
            assert radius == (F(published) if published is not None else None)
            assert max(a for a, b in all_values) == F(cap['worst_risk_eta_0'])
            assert max(b for a, b in all_values) == F(cap['worst_risk_eta_1'])
            radii[pct] = radius
            cap_rows[pct] = by_date
            boundary_counts[str(radius)] += 1
            totals['witnesses'] += witness_check(cap, radius, by_date, q, delta)
        knots = sorted({F(0), F(1)} | {r for r in radii.values() if r is not None})
        tests = set(knots)
        for left, right in pairwise(knots):
            tests.update([left + (right-left)/20, (left+right)/2, right - (right-left)/20])
        prior_risk = {}
        prior_pass = set(CAPS)
        for eta in sorted(tests):
            accepted = set()
            for pct, by_date in cap_rows.items():
                worst_by_cal = []
                for origin, (_, values) in by_date.items():
                    value = upper(values, eta)
                    assert prior_risk.get((pct,origin), F(0)) <= value
                    prior_risk[pct,origin] = value
                    worst_by_cal.append(value)
                    totals['calendar_risks'] += 1
                if max(worst_by_cal) <= ALPHA:
                    accepted.add(pct)
            admitted = {pct for pct, r in radii.items() if r is not None and eta <= r}
            assert accepted == admitted and accepted <= prior_pass and accepted
            if eta in (0,1):
                assert max(accepted) == case[f'cap_eta_{int(eta)}_pct']
            prior_pass = accepted
            totals['whole_cap_sets'] += 1
        if any(radius is not None and radius < 1 for radius in radii.values()):
            changed_by_method[method, 'set'] += 1
        if case['cap_eta_0_pct'] != case['cap_eta_1_pct']:
            changed_by_method[method, 'maximum'] += 1
    assert seen == expected
    assert totals['r28_calendar_risks'] == result['verification']['eta_zero_matches_r28']
    assert len(seen) == result['verification']['risk_slices']
    assert sum(changed_by_method[m, 'maximum'] for m in ('kelly', 'markowitz')) == result['verification']['selected_cap_decreases']
    print('result_sha256', sha256(raw_result).hexdigest())
    print('slices', len(seen), 'cap_limits', sum(boundary_counts.values()),
          'R28_calendar_risks', totals['r28_calendar_risks'])
    print('calendar_risks_with_monotonicity', totals['calendar_risks'],
          'whole_cap_sets', totals['whole_cap_sets'], 'binding_witnesses', totals['witnesses'])
    print('maximum_eta_counts', dict(sorted(boundary_counts.items())))
    for method in ('kelly', 'markowitz'):
        print(method, 'slices_with_set_change', changed_by_method[method, 'set'],
              'slices_with_maximum_change', changed_by_method[method, 'maximum'])


if __name__ == '__main__':
    main()
