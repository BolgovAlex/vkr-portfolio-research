"""Точные границы годового риска при разных связях весов сценариев."""

from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
LIMITS = ('independent', 'first_session_sign', 'full_scenario')


def excess_groups(atoms, policy, threshold, grouping, within_stress):
    """Вес группы, базовая вероятность, приращение вероятности в группе."""
    groups = defaultdict(lambda: (Q(0), Q(0), Q(0)))
    for atom in atoms:
        mass = Q(atom['mass'])
        losses = [Q(decimal) for decimal in atom['terminal_losses_usd'][policy]]
        base = Q(losses[0] > threshold)
        if within_stress is None:
            adverse = Q(losses[1] > threshold)
        else:
            adverse = (1 - within_stress) * (losses[1] > threshold) + within_stress * (losses[2] > threshold)
        label = grouping(atom)
        weight, baseline, change = groups[label]
        groups[label] = weight + mass, baseline + mass * base, change + mass * (adverse - base)
    assert groups and all(mass > 0 for mass, _, _ in groups.values())
    assert sum(mass for mass, _, _ in groups.values()) == 1
    return groups


def segments(groups, maximize):
    return sorted(((change / mass, label, mass) for label, (mass, _, change) in groups.items()),
                  key=lambda row: row[0], reverse=maximize)


def bound(groups, mass, *, maximize):
    assert 0 <= mass <= 1
    probability = sum(baseline for _, baseline, _ in groups.values())
    remaining = mass
    witness = {}
    for slope, label, capacity in segments(groups, maximize):
        taken = min(remaining, capacity)
        probability += taken * slope
        witness[label] = taken / capacity
        remaining -= taken
    assert remaining == 0 and 0 <= probability <= 1
    return probability, witness


def safe_mass_through(groups, tail):
    """Конец непрерывного допустимого диапазона, начинающегося с нулевой массы."""
    probability = sum(baseline for _, baseline, _ in groups.values())
    if probability > tail:
        return None
    mass = Q(0)
    for slope, _, capacity in segments(groups, True):
        if probability + slope * capacity > tail:
            return mass + (tail - probability) / slope
        probability += slope * capacity
        mass += capacity
    return mass


def evaluation(atoms, policy, threshold, alpha, mass, grouping, *, within_stress=None):
    groups = excess_groups(atoms, policy, threshold, grouping, within_stress)
    least, best_witness = bound(groups, mass, maximize=False)
    most, worst_witness = bound(groups, mass, maximize=True)
    support = sorted({Q(loss) for atom in atoms for loss in atom['terminal_losses_usd'][policy]})
    tail = 1 - alpha
    var = []
    for maximize in (False, True):
        for candidate in support:
            candidate_groups = excess_groups(atoms, policy, candidate, grouping, within_stress)
            if bound(candidate_groups, mass, maximize=maximize)[0] <= tail:
                var.append(str(candidate))
                break
    assert len(var) == 2 and least <= most
    safe = safe_mass_through(groups, tail)
    return {
        'strict_exceedance_bounds': [str(least), str(most)],
        'var_usd_bounds': var,
        'safe_adverse_mass_through': None if safe is None else str(safe),
        'status_for_all_admissible_weights': 'passes' if most <= tail else 'exceeds' if least > tail else 'depends_on_weights',
        'conditional_adverse_probability_witnesses': [
            {label: str(probability) for label, probability in sorted(witness.items())}
            for witness in (best_witness, worst_witness)
        ],
    }


def independent(_):
    return 'all'


def first_session(atom):
    return 'negative' if Q(atom['modeled_first_session_spy_return']) < 0 else 'nonnegative'


def scenario(atom):
    return f"{atom['origin']}/{atom['regime']}"


def donor(atom):
    return atom['origin']


def analyze(inputs):
    report = {}
    q = Q(inputs['joint_reference_access_mass'])
    for period, atoms in inputs['joint'].items():
        report[period] = {
            name: {
                rule: evaluation(atoms, name, Q(profile['limit_usd']), Q(profile['alpha']), q, grouping)
                for rule, grouping in zip(LIMITS, (independent, first_session, scenario))
            }
            for name, profile in inputs['joint_profiles'].items()
        }
    stress = inputs['persistent_stress']
    s, mix = Q(stress['reference_mass']), Q(stress['interruption_within_stress'])
    report['persistent_stress'] = {
        name: {
            rule: evaluation(stress['atoms'], name, Q(profile['limit_usd']), Q(profile['alpha']), s,
                             grouping, within_stress=mix)
            for rule, grouping in (('independent', independent), ('donor_dependence', donor))
        }
        for name, profile in stress['profiles'].items()
    }
    return report


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    source = (HERE / 'inputs.json').read_bytes()
    results = {'inputs_sha256': sha256(source).hexdigest(), 'results': analyze(json.loads(source))}
    payload = json.dumps(results, indent=2, ensure_ascii=False) + '\n'
    target = HERE / 'evidence.json'
    if args.check:
        assert target.read_text() == payload
    else:
        target.write_text(payload)
