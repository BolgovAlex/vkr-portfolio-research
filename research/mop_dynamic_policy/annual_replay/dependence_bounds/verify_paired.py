"""Bound the improvement probability for two policies on the same joint law."""

import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from research.mop_dynamic_policy.annual_replay.dependence_bounds.verify import (
    GRID, FAMILIES, PUBLISHED, STRESS, affine_cuts, bounded_masses,
    independent_probability, outcomes,
)


HERE = Path(__file__).resolve().parent
STANDARD = 'boosted_standard'
CANDIDATE = 'boosted_risk_10bp'


def improvement_events(first, second, threshold):
    improvements = []
    for first_row, second_row in zip(first, second, strict=True):
        events = []
        for original, candidate in zip(first_row, second_row, strict=True):
            if candidate > threshold >= original:
                raise ValueError(f'Вложенность событий нарушена при пороге {threshold}')
            events.append(original > threshold >= candidate)
        improvements.append(tuple(events))
    return tuple(improvements)


def zero_lower_ranges(lines):
    start, end = Fraction(0), Fraction(1)
    for intercept, slope in lines:
        if slope > 0:
            end = min(end, -intercept / slope)
        elif slope < 0:
            start = max(start, -intercept / slope)
        elif intercept > 0:
            return []
    return [(start, end)] if start <= end else []


def calculate():
    market_weights, losses = outcomes()
    result = {}
    for family in FAMILIES:
        result[family] = {}
        for threshold in (10000, 25000):
            events = improvement_events(losses[family][STANDARD], losses[family][CANDIDATE], threshold)
            opposite = tuple(tuple(not hit for hit in row) for row in events)
            positive = tuple(affine_cuts(events, market_weights))
            negative = tuple(affine_cuts(opposite, market_weights))
            estimates = {}
            for q in GRID:
                lower, upper = bounded_masses(positive, negative, q)
                independent = independent_probability(events, market_weights, q)
                if not Fraction(0) <= lower <= independent <= upper <= Fraction(1):
                    raise ValueError('Несогласованный интервал парного улучшения')
                estimates[str(q)] = {'lower': lower, 'independent': independent, 'upper': upper}
            lower_lines = sorted({(1 - a, -b) for a, b in negative})
            result[family][str(threshold)] = {
                'improvement_events': events,
                'risk_decrease': estimates,
                'lower_risk_reduction_lines': lower_lines,
                'ranges_with_zero_lower_reduction': zero_lower_ranges(lower_lines),
            }
    return {
        'input_sha256': {str(path.relative_to(HERE.parent)): hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in (PUBLISHED, STRESS, HERE / 'PAIRED_PROTOCOL.md')},
        'method': CANDIDATE,
        'reference': STANDARD,
        'result': result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result_paired.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Парный эффект на общем законе расходится с result_paired.json\n')
        print('Парные границы для общего закона совпали')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
