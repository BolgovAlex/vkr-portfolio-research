"""Verify exact cap changes under continuous terminal equity haircuts."""

from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import pairwise, product
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
INFORMATION = HERE.parent
BOOKS = INFORMATION.parent
sys.path.extend((str(INFORMATION), str(INFORMATION / 'within_sign')))

from risk import dot, feasible_vertices, risk_planes
from study import book_losses, partitions


def load_inputs(protocol):
    inputs = {}
    for path, digest in protocol['sha256_relative_to_annual_joint_caps'].items():
        raw = (BOOKS / path).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f'Input checksum differs: {path}')
        inputs[path] = raw
    return inputs


def terminal_accounts(reports, key, members):
    base = book_losses(reports, key, Q(0))
    full_writeoff = book_losses(reports, key, Q(1))
    modes = sorted(base)
    if modes != [0, 1, 2] or sorted(full_writeoff) != modes:
        raise ValueError(f'Unexpected regimes in {key}')
    for mode in modes:
        if not (set(members) <= base[mode].keys() and set(members) <= full_writeoff[mode].keys()):
            raise ValueError(f'Missing complete book in {key}, regime {mode}')
    accounts = {}
    for mode, case in product(modes, members):
        loss = base[mode][case]
        accounts[mode, case] = (loss, full_writeoff[mode][case] - loss)
    if any(retained < 0 for _, retained in accounts.values()):
        raise ValueError(f'Negative retained equity in {key}')
    return accounts


def crossing_books(accounts, limit, lower, upper):
    events = defaultdict(list)
    for (origin, cap), leaves in accounts.items():
        for (regime, branch), (loss, retained) in leaves.items():
            if not retained:
                continue
            crossing = (limit - loss) / retained
            if lower <= crossing <= upper:
                assert loss + crossing * retained == limit
                events[crossing].append({
                    'calendar_origin': origin, 'cap_pct': cap, 'regime': regime, 'branch': branch,
                    'loss_without_haircut_usd': loss, 'retained_equity_usd': retained,
                })
    return dict(sorted(events.items()))


def upper_risks(accounts, haircut, limit, members, masses, negative, q, delta, vertices):
    risks = {}
    for key, leaves in accounts.items():
        exceeds = {leaf: int(loss + haircut * retained > limit)
                   for leaf, (loss, retained) in leaves.items()}
        baseline = tuple(exceeds[i, 'base'] for i in range(3))
        affected = tuple(Q(sum(exceeds[i, case] for case in members), len(members)) for i in range(3))
        risk = min(plane.at(q, delta) for plane in risk_planes(masses, baseline, affected, negative))
        changes = tuple(m * (f - b) for m, f, b in zip(masses, affected, baseline, strict=True))
        independently_computed = max(dot(masses, baseline) + dot(changes, law) for law in vertices)
        if risk != independently_computed:
            raise ValueError(f'Upper envelope and vertex oracle differ at {key}, h={haircut}')
        risks[key] = risk
    return risks


def admission(risks, caps, alpha):
    worst_risk = {cap: max(risk for (_, ceiling), risk in risks.items() if ceiling == cap) for cap in caps}
    passing = [cap for cap in caps if worst_risk[cap] <= alpha]
    return {'passing_caps_pct': passing, 'selected_pct': max(passing, default=None)}


def endpoint_reference(previous, method, haircut, family, q, delta):
    caps = previous['risk_surfaces'][f'{method}/haircut={haircut}/{family}']
    return {
        (row['origin'], int(cap)): min(
            Q(plane['constant']) + q * Q(plane['q']) + delta * Q(plane['delta'])
            for plane in row['planes']
        )
        for cap, rows in caps.items() for row in rows
    }


def sweep(lower, upper, events, evaluate, caps, alpha):
    knots = sorted({lower, upper, *events})
    ranges = [(lower, lower, True)] + [(left, right, False) for left, right in pairwise(knots)]
    phases = []
    endpoints = {}
    prior = None
    checks = 0
    for left, right, left_included in ranges:
        risks = evaluate(right)
        checks += len(risks)
        if left < right:
            midpoint = evaluate((left + right) / 2)
            checks += len(midpoint)
            if midpoint != risks:
                raise ValueError(f'Risk changes inside the proposed interval ({left}, {right}]')
        if prior is not None and any(risk < prior[key] for key, risk in risks.items()):
            raise ValueError(f'Upper risk decreases at h={right}')
        if right in (lower, upper):
            endpoints[right] = risks
        decision = admission(risks, caps, alpha)
        if phases and phases[-1]['admission'] == decision:
            phases[-1]['through'] = right
        else:
            failures = [
                {'calendar_origin': origin, 'cap_pct': cap,
                 'prior_upper_risk': prior[origin, cap], 'upper_risk_after_break': risk}
                for (origin, cap), risk in risks.items()
                if prior is not None and prior[origin, cap] <= alpha < risk
            ]
            phases.append({'from': left, 'from_inclusive': left_included, 'through': right,
                           'admission': decision, 'new_failures': failures})
        prior = risks
    return phases, endpoints, checks


def calculate():
    frozen_protocol = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(frozen_protocol)
    inputs = load_inputs(protocol)
    base = json.loads(inputs['protocol.json'])
    study = json.loads(inputs['information_series/protocol.json'])
    reference = json.loads(inputs['information_series/within_sign/result.json'])
    markets = json.loads(inputs['calibration.json'])
    by_sign, _ = partitions(markets)
    negative = tuple(by_sign['first_sign']['negative'])
    masses = tuple(Q(row['weight']) for row in sorted(markets['regimes'], key=lambda row: row['id']))
    reports = {base['origin']: json.loads(gzip.decompress(inputs['paths.json.gz'])),
               **json.loads(gzip.decompress(inputs['transfer/paths.json.gz']))}
    if sorted(reports) != study['calendar_origins'] or sum(masses) != 1 or len(negative) != 2:
        raise ValueError('Calendar or conditional-law basis differs')
    lower, upper = map(Q, protocol['haircut_domain'])
    caps = study['ceiling_percent']
    limit = Q(study['loss_event_strictly_greater_than_usd'])
    alpha = Q(study['maximum_exceedance_probability'])
    comparisons = []
    all_events = {}
    vertex_checks = endpoint_checks = 0
    for control, method in product(protocol['controls'], study['methods']):
        family = control['family']
        q = Q(control['family_mass_q'])
        members = base['families'][family]
        accounts = {
            (origin, cap): terminal_accounts(reports[origin], f"{study['profile']}/{method}/{cap}",
                                             ('base', *members))
            for origin, cap in product(sorted(reports), caps)
        }
        events = crossing_books(accounts, limit, lower, upper)
        all_events[f'{method}/{family}'] = [
            {'haircut': haircut, 'books': books} for haircut, books in events.items()
        ]
        for delta_text in control['delta']:
            delta = Q(delta_text)
            vertices = feasible_vertices(masses, negative, q, delta)

            def evaluate(haircut):
                return upper_risks(accounts, haircut, limit, members, masses, negative, q, delta, vertices)

            phases, endpoints, checked = sweep(lower, upper, events, evaluate, caps, alpha)
            vertex_checks += checked
            for haircut, risks in endpoints.items():
                if risks != endpoint_reference(reference, method, haircut, family, q, delta):
                    raise ValueError(f'R28 endpoint differs for {method}, {family}, q={q}, delta={delta}, h={haircut}')
                endpoint_checks += len(risks)
            comparisons.append({'method': method, 'family': family, 'q': q, 'delta': delta, 'phases': phases})
    return {'protocol_sha256': sha256(frozen_protocol).hexdigest(), 'alpha': alpha, 'terminal_loss_usd': limit,
            'haircut_axes': [lower, upper], 'risk_event_thresholds': all_events, 'comparisons': comparisons,
            'verification': {'slices_by_method': len(comparisons), 'risk_values_checked_with_vertices': vertex_checks,
                             'calendar_cap_endpoint_checks_against_r28': endpoint_checks}}


def main():
    if not __debug__:
        raise SystemExit('Run without -O to retain arithmetic checks')
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = calculate()
    raw = (json.dumps(result, indent=2, default=str) + '\n').encode()
    target = HERE / 'result.json'
    if args.check:
        if target.read_bytes() != raw:
            raise SystemExit('result.json differs')
    else:
        target.write_bytes(raw)
    print(json.dumps(result['verification'], sort_keys=True))


if __name__ == '__main__':
    main()
