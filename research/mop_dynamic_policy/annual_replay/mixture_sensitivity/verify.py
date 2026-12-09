"""Compare four matched terminal states without re-estimating regime probabilities."""

import argparse
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
STRESS = HERE.parent / 'result.json'
NOMINAL = HERE.parents[1] / 'nominal_backtest/result.json'
SENSITIVITY = NOMINAL.parent / 'slippage_sensitivity/result.json'
END = '2020-12-30'
CAPITAL = 100_000
PAIRS = {
    'forecast': ('boosted_standard', 'historical_standard'),
    'orders': ('boosted_risk_10bp', 'boosted_standard'),
}


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def nominal_on_cutoff(book):
    marks = [row['nav_usd'] for row in book['daily'] if row['date'] == END]
    if len(marks) != 1:
        raise ValueError(f'Ожидалась одна дневная отметка {END}')
    return Fraction(marks[0])


def stress_on_cutoff(book):
    if book['status'] != 'complete' or book['last_reconciled_date'] != END:
        raise ValueError('Годовой сценарный исход не завершен до общей отсечки')
    return CAPITAL - Fraction(book['terminal_loss_usd'])


def raw_outcomes():
    annual = load(STRESS)
    nominal = load(NOMINAL)['branches']
    paths = annual['market_weights']
    weights = tuple(Fraction(value) for value in paths.values())
    if sum(weights) != 1 or len(paths) != 3 or annual['calendar']['terminal'] != END:
        raise ValueError('Некорректная поддержка рыночных траекторий')
    outcomes = {}
    for key in ('historical_standard', 'boosted_standard'):
        outcomes[key] = {
            'stress': tuple(stress_on_cutoff(annual['books'][path][key]) for path in paths),
            'nominal': nominal_on_cutoff(nominal[key]),
        }
    key = 'boosted_risk_10bp'
    outcomes[key] = {
        'stress': tuple(stress_on_cutoff(annual['price_objective_10bp']['books'][path][key]) for path in paths),
        'nominal': nominal_on_cutoff(load(SENSITIVITY)['branch']),
    }
    return paths, weights, outcomes


def decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def mix_cross(stress, observed):
    if min(stress, observed) <= 0 <= max(stress, observed) and stress != observed:
        return stress / (stress - observed)
    return None


def describe_contrast(effects, nominal, weights):
    average = sum(value * weight for value, weight in zip(effects, weights, strict=True))
    extremes = min(effects), max(effects)
    crossings = [point for value in extremes if (point := mix_cross(value, nominal)) is not None]
    if extremes[0] <= 0 <= extremes[1]:
        crossings.append(type(nominal)(0))
    if nominal == 0:
        crossings.append(type(nominal)(1))
    return {
        'on_stress_paths': effects, 'stress_mix': average, 'nominal_path': nominal,
        'native_mass_at_crossing': mix_cross(average, nominal),
        'native_mass_crossing_range_arbitrary_stress_weights': [min(crossings), max(crossings)] if crossings else None,
    }


def risk_by_threshold(paths, weights):
    risks = {}
    for threshold in (10000, 25000):
        stress = sum(weight for nav, weight in zip(paths['stress'], weights, strict=True) if CAPITAL - nav > threshold)
        observed = int(CAPITAL - paths['nominal'] > threshold)
        minimum_mass = {}
        for alpha in (Fraction(1, 20), Fraction(1, 100)):
            if stress <= alpha:
                minimum_mass[str(alpha)] = Fraction(0)
            elif observed <= alpha:
                minimum_mass[str(alpha)] = (stress - alpha) / (stress - observed)
            else:
                minimum_mass[str(alpha)] = None
        risks[str(threshold)] = {'stress_exceedance': Fraction(stress), 'nominal_exceedance': observed,
                                 'min_nominal_mass': minimum_mass}
    return risks


def calculate():
    paths, weights, outcomes = raw_outcomes()
    contrasts = {}
    for name, (left, right) in PAIRS.items():
        first, second = outcomes[left], outcomes[right]
        pair_values = tuple(zip(first['stress'], second['stress'], strict=True))
        stress_nav = tuple(x - y for x, y in pair_values)
        nominal_nav = first['nominal'] - second['nominal']
        with localcontext() as context:
            context.prec = 48
            stress_log = tuple((decimal(x / y)).ln() for x, y in pair_values)
            nominal_log = (decimal(first['nominal'] / second['nominal'])).ln()
            log_contrast = describe_contrast(stress_log, nominal_log, tuple(map(decimal, weights)))
        contrasts[name] = {'first': left, 'second': right,
                           'nav_usd': describe_contrast(stress_nav, nominal_nav, weights),
                           'log_growth': log_contrast}
    return {
        'input_sha256': {str(path.relative_to(HERE.parents[1])): hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in (STRESS, NOMINAL, SENSITIVITY, HERE / 'PROTOCOL.md')},
        'end': END, 'market_weights': paths, 'outcomes': outcomes, 'contrasts': contrasts,
        'risk': {name: risk_by_threshold(result, weights) for name, result in outcomes.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Пересчет смеси расходится с result.json\n')
        print('Парные эффекты и пороги смеси совпали')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
