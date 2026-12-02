"""Verify exact paired VaR and ES bounds on the already frozen R26/R27 books."""

import argparse
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_inputs(protocol):
    results = {}
    for name, fingerprint in protocol['input_sha256'].items():
        payload = (ROOT / name).read_bytes()
        if sha256(payload).hexdigest() != fingerprint:
            raise ValueError(f'Input digest differs: {name}')
        results[name] = json.loads(payload)
    series = results['annual_forecast_pair/sensitivity_summary.json']['sensitivity']['series']
    hp = results['hp_carry_sensitivity/checkpoints/summary.json']['post_hoc']
    return {'series_R26': series, 'separated_price_only': hp['price_only'],
            'separated_price_and_dividend': hp['price_and_dividend']}


def book_path(case, forecast, variant):
    regime, access = case['regime'], case['access']
    if access == 'separated_1':
        return ROOT / 'hp_carry_sensitivity/checkpoints' / f'regime_{regime}-{forecast}-{variant}.json.gz'
    return ROOT / 'annual_forecast_pair/checkpoints_certified' / f'regime_{regime}-{access}-{forecast}.json.gz'


def verify_arm(arm, forecast, family, variant, protocol, verified):
    regime_weights = {key: Fraction(weight) for key, weight in protocol['regime_weights'].items()}
    expected = {(regime, access) for regime in regime_weights
                for access in ('published', f'{family}_0', f'{family}_1')}
    losses = {}
    for case in arm['cases']:
        regime, access = case['regime'], case['access']
        key = (regime, access)
        weight = regime_weights[regime] * (Fraction(1, 2) if access == 'published' else Fraction(1, 4))
        if key in losses or Fraction(case['weight']) != weight:
            raise ValueError(f'Repeated case or inconsistent reference weight: {key}')
        file = book_path(case, forecast, variant)
        raw = file.read_bytes()
        if sha256(raw).hexdigest() != case['checkpoint_sha256']:
            raise ValueError(f'Book digest differs: {file.name}')
        book = json.loads(gzip.decompress(raw))
        ledger = book['ledger']
        loss = Fraction(protocol['initial_usd']) - Fraction(ledger['nav_on_common_last_mark_usd'])
        label_matches = book.get('variant') == variant if access == 'separated_1' else book.get('access') == access
        if (
            (book['regime'], book['forecast'], book['status']) != (regime, forecast, 'complete')
            or not label_matches
            or ledger['last_mark'] != protocol['terminal_session']
            or ledger['reconciled_marks'] != protocol['valuation_marks']
            or loss != Fraction(book['terminal_loss_usd'])
            or loss != Fraction(case['loss_usd'])
        ):
            raise ValueError(f'Book identity or loss differs: {file.name}')
        verified.add(file)
        losses[key] = loss
    if losses.keys() != expected or Fraction(arm['complete_mass']) != 1 or Fraction(arm['unresolved_mass']):
        raise ValueError('Missing or incomplete paired book')
    return losses


def tail_metrics(losses, weights, tail):
    ordered = sorted((losses[key], mass) for key, mass in weights.items() if mass)
    running = Fraction(0)
    for loss, mass in ordered:
        running += mass
        if running >= 1 - tail:
            var = loss
            break
    remainder, contribution = tail, Fraction(0)
    for loss, mass in reversed(ordered):
        used = min(remainder, mass)
        contribution += used * loss
        remainder -= used
        if not remainder:
            return var, contribution / tail
    raise ValueError('An incomplete law cannot produce a tail metric')


def paired_tail_difference(control, candidate, law, tail):
    return tuple(b - a for a, b in zip(tail_metrics(control, law, tail),
                                       tail_metrics(candidate, law, tail), strict=True))


def bounds(arms, family, variant, protocol, verified):
    control, candidate = [verify_arm(arms[forecast], forecast, family, variant, protocol, verified)
                          for forecast in protocol['forecasts']]
    regime_weights = {key: Fraction(weight) for key, weight in protocol['regime_weights'].items()}
    tails = [Fraction(mass) for mass in protocol['tail_masses']]
    if sum(regime_weights.values()) != 1:
        raise ValueError('Regime probabilities must have total mass one')
    tail_regime = max(control, key=control.get)[0]
    if regime_weights[tail_regime] <= max(tails):
        raise ValueError('The common tail regime is too light')
    for arm in (control, candidate):
        if min(arm[key] for key in arm if key[0] == tail_regime) <= max(
            arm[key] for key in arm if key[0] != tail_regime
        ):
            raise ValueError('The tail is not confined to one regime for both forecasts')
    differences = {key[1]: candidate[key] - control[key] for key in control if key[0] == tail_regime}
    within_regime_witness = [min(differences, key=differences.get), max(differences, key=differences.get)]
    lower, upper = [differences[access] for access in within_regime_witness]

    reference = {key: regime_weights[key[0]] * (Fraction(1, 2) if key[1] == 'published' else Fraction(1, 4))
                 for key in control}
    other_regimes = {(key, 'published'): mass for key, mass in regime_weights.items() if key != tail_regime}
    witnesses = []
    for access, target in zip(within_regime_witness, (lower, upper), strict=True):
        law = other_regimes | {(tail_regime, access): regime_weights[tail_regime]}
        for tail in tails:
            if paired_tail_difference(control, candidate, law, tail) != (target, target):
                raise ValueError('The extremizing law does not attain the paired bound')
        witnesses.append({'tail_access': access, 'regime_access': {key[0]: key[1] for key in law}})
    symmetric_law = other_regimes | {
        (tail_regime, f'{family}_{number}'): regime_weights[tail_regime] / 2 for number in range(2)
    }
    if any(paired_tail_difference(control, candidate, symmetric_law, tail) != (upper, upper)
           for tail in tails):
        raise ValueError('The equal-weight mask law did not reach the upper bound')
    reference_tail = {}
    for tail in tails:
        metrics = {}
        for forecast, arm in zip(protocol['forecasts'], (control, candidate), strict=True):
            var, es = tail_metrics(arm, reference, tail)
            metrics[forecast] = {'VaR': str(var), 'ES': str(es)}
            if metrics[forecast] != {name: arms[forecast]['tail'][str(1 - tail)][name + '_usd']
                                     for name in ('VaR', 'ES')}:
                raise ValueError(f'Reference tail differs: {forecast}')
        reference_tail[str(1 - tail)] = metrics
    return {'tail_regime': tail_regime, 'tail_regime_mass': str(regime_weights[tail_regime]),
            'paired_differences_in_tail_usd': {key: str(value) for key, value in differences.items()},
            'difference_bounds_usd': [str(lower), str(upper)], 'witnesses': witnesses,
            'equal_weight_masks_witness': {f'{key[0]}/{key[1]}': str(mass) for key, mass in symmetric_law.items()},
            'reference_tail': reference_tail}


def calculate():
    raw_protocol = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(raw_protocol)
    verified = set()
    result = {}
    for name, scenario in load_inputs(protocol).items():
        family = 'series' if name == 'series_R26' else 'separated'
        variant = name.removeprefix('separated_')
        result[name] = bounds(scenario['arms'], family, variant, protocol, verified)
    return {'protocol_sha256': sha256(raw_protocol).hexdigest(), 'verified_unique_books': len(verified),
            'comparisons': result}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    target = HERE / 'result.json'
    result = (json.dumps(calculate(), indent=2) + '\n').encode()
    if args.check:
        if target.read_bytes() != result:
            raise SystemExit('result.json differs')
        print('result.json: OK')
    else:
        target.write_bytes(result)
