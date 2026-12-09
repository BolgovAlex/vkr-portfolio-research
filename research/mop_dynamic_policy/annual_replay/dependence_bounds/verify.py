"""Exact threshold risk under unknown dependence with common market and execution masses."""

import argparse
from fractions import Fraction
import hashlib
from itertools import combinations
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PUBLISHED = HERE.parent / 'result.json'
STRESS = HERE.parent / 'execution_stress/result.json'
METHODS = ('historical_standard', 'boosted_standard', 'boosted_risk_10bp')
FAMILIES = ('series', 'separated')
GRID = tuple(Fraction(value, 100) for value in (0, 1, 5, 10, 25, 50, 100))


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def outcomes():
    published, stress = load(PUBLISHED), load(STRESS)
    if published['calendar'] != stress['calendar'] or published['market_weights'] != stress['market_weights']:
        raise ValueError('Годовые ленты имеют разные календарь или массы рынка')
    markets = tuple(published['market_weights'])
    market_weights = tuple(Fraction(value) for value in published['market_weights'].values())
    if len(markets) != 3 or sum(market_weights) != 1:
        raise ValueError('Ожидались три годовые рыночные массы с суммой 1')
    terminal = published['calendar']['terminal']
    result = {}
    for family in FAMILIES:
        result[family] = {}
        for method in METHODS:
            rows = []
            for market in markets:
                base = (published['price_objective_10bp']['books'][market][method]
                        if method == 'boosted_risk_10bp' else published['books'][market][method])
                books = [base, *(stress['books'][market][f'{family}_{mask}'][method] for mask in (0, 1))]
                if any(book['status'] != 'complete' or book['last_reconciled_date'] != terminal for book in books):
                    raise ValueError(f'Незавершенный годовой исход, {family}, {method}, {market}')
                rows.append(tuple(Fraction(book['terminal_loss_usd']) for book in books))
            result[family][method] = tuple(rows)
    return market_weights, result


def affine_cuts(events, market_weights):
    """Use event-graph min cuts to derive all lines defining the upper envelope of attainable mass."""
    rows = range(len(market_weights))
    for size in range(len(rows) + 1):
        for left in combinations(rows, size):
            active = {column for row in left for column, hit in enumerate(events[row]) if hit}
            active_base = int(0 in active)
            row_mass = sum(market_weights[row] for row in rows if row not in left)
            yield row_mass + active_base, Fraction(len(active) - active_base, 2) - active_base


def independent_probability(events, market_weights, q):
    execution = (1 - q, q / 2, q / 2)
    return sum((mass * consequence for row, mass in zip(events, market_weights, strict=True)
                for hit, consequence in zip(row, execution, strict=True) if hit), Fraction(0))


def bounded_masses(positive, negative, q):
    lower = 1 - min(a + b * q for a, b in negative)
    upper = min(a + b * q for a, b in positive)
    return lower, upper


def acceptance_intervals(cuts, limit):
    intervals = []
    for intercept, slope in sorted(set(cuts)):
        if slope > 0 and intercept <= limit:
            intervals.append((Fraction(0), min(Fraction(1), (limit - intercept) / slope)))
        elif slope < 0 and intercept + slope <= limit:
            intervals.append((max(Fraction(0), (limit - intercept) / slope), Fraction(1)))
        elif slope == 0 and intercept <= limit:
            return [(Fraction(0), Fraction(1))]
    merged = []
    for lower, upper in sorted(intervals):
        if merged and lower <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(upper, merged[-1][1])
        else:
            merged.append((lower, upper))
    return merged


def threshold_result(losses, market_weights, threshold):
    events = tuple(tuple(loss > threshold for loss in row) for row in losses)
    opposite = tuple(tuple(not hit for hit in row) for row in events)
    positive = tuple(affine_cuts(events, market_weights))
    negative = tuple(affine_cuts(opposite, market_weights))
    risk = {}
    for q in GRID:
        lower, upper = bounded_masses(positive, negative, q)
        independent = independent_probability(events, market_weights, q)
        if not 0 <= lower <= independent <= upper <= 1:
            raise ValueError(f'Недопустимый интервал вероятностей при {q}')
        if q == 0 and lower != upper:
            raise ValueError('При нулевой массе масок связь не меняет вероятность')
        risk[str(q)] = {'lower': lower, 'independent': independent, 'upper': upper}
    return {
        'events': events,
        'risk': risk,
        'upper_risk_cut_lines': sorted(set(positive)),
        'ranges_where_upper_risk_passes': {
            str(limit): acceptance_intervals(positive, limit)
            for limit in (Fraction(1, 20), Fraction(1, 100))
        },
    }


def calculate():
    market_weights, losses = outcomes()
    return {
        'input_sha256': {str(path.relative_to(HERE.parent)): hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in (PUBLISHED, STRESS, HERE / 'PROTOCOL.md')},
        'market_weights': market_weights,
        'result': {family: {method: {str(t): threshold_result(values, market_weights, t) for t in (10000, 25000)}
                            for method, values in methods.items()}
                   for family, methods in losses.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Точные границы расходятся с result.json\n')
        print('Границы связи рынка и исполнения совпали')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
