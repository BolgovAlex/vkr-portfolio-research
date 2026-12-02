"""Compute and verify a continuous within-sign sensitivity on the R27 books."""

from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import combinations, pairwise, product
import json
from pathlib import Path
import sys

from risk import (Line, Plane, arrangement, ceiling_rule, dot, feasible_vertices,
                  line_crossing, midpoint_samples, numeric_rule, risk_planes)

HERE = Path(__file__).resolve().parent
R27 = HERE.parent
BOOKS = R27.parent
sys.path.insert(0, str(R27))

from curves import value
from study import book_losses, partitions, verified_inputs


def check_endpoint(planes, delta, reference):
    curve = tuple((Q(q), Q(risk)) for q, risk in reference)
    points = {q for q, _ in curve}
    lines = [Line(p.constant + delta * p.delta, p.q) for p in planes]
    for left, right in combinations(lines, 2):
        crossing = line_crossing(left, right)
        if crossing is not None and 0 < crossing < 1:
            points.add(crossing)
    for q in points:
        assert min(line.at(q) for line in lines) == value(curve, q)


def collect_rows():
    protocol_bytes = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(protocol_bytes)
    frozen = {}
    for name, digest in protocol['sha256_relative_to_annual_joint_caps'].items():
        raw = (BOOKS / name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f'Input checksum differs: {name}')
        frozen[name] = raw
    previous = json.loads(frozen['information_series/protocol.json'])
    prior_rows = json.loads(gzip.decompress(frozen['information_series/result.json.gz']))['risk_rows']
    inputs = verified_inputs(previous)
    markets = json.loads(inputs['calibration.json'])
    groups, first_returns = partitions(markets)
    negative = tuple(groups['first_sign']['negative'])
    masses = tuple(Q(row['weight']) for row in sorted(markets['regimes'], key=lambda row: row['id']))
    assert sorted(first_returns) == [0, 1, 2] and len(negative) == 2 and sum(masses) == 1

    settings = json.loads(inputs['protocol.json'])
    dates = {settings['origin']: json.loads(gzip.decompress(inputs['paths.json.gz'])),
             **json.loads(gzip.decompress(inputs['transfer/paths.json.gz']))}
    assert sorted(dates) == previous['calendar_origins']
    limit = previous['loss_event_strictly_greater_than_usd']
    alpha = Q(previous['maximum_exceedance_probability'])
    grouped = defaultdict(lambda: defaultdict(list))
    for date, method, cap, haircut in product(sorted(dates), previous['methods'],
                                              previous['ceiling_percent'], previous['terminal_equity_haircuts']):
        losses = book_losses(dates[date], f"{previous['profile']}/{method}/{cap}", Q(haircut))
        assert set(losses) == {0, 1, 2}
        if any(set(books) != set(settings['access']) for books in losses.values()):
            raise ValueError(f'Incomplete books at {date}, {method}, {cap}')
        observed_masses = {report['mode']: Q(report['market']['weight']) for report in dates[date]}
        assert tuple(observed_masses[i] for i in range(3)) == masses
        baseline = tuple(int(losses[i]['base'] > limit) for i in range(3))
        for family, members in settings['families'].items():
            assert len(members) == 2
            affected = tuple(Q(sum(losses[i][leaf] > limit for leaf in members), 2) for i in range(3))
            planes = risk_planes(masses, baseline, affected, negative)
            for delta, info in [(0, 'first_sign'), (1, 'full_path')]:
                key = f'{date}/{method}/{cap}/{haircut}/{info}/{family}'
                check_endpoint(planes, delta, prior_rows[key]['upper'])
            grouped[(method, haircut, family)][cap].append({
                'origin': date, 'base_indicators': baseline, 'pair_fractions': affected, 'planes': planes,
            })
    return grouped, masses, negative, first_returns, alpha, sha256(protocol_bytes).hexdigest()


def decision_map(cases, alpha):
    breaks, lines = arrangement(cases, alpha)
    bands = []
    for left, right in pairwise(breaks):
        rule = ceiling_rule(cases, (left + right) / 2, alpha)
        actual_at_left = numeric_rule(ceiling_rule(cases, left, alpha), left)
        if bands and bands[-1][2] == rule and numeric_rule(rule, left) == actual_at_left:
            bands[-1] = (bands[-1][0], right, rule)
        else:
            bands.append((left, right, rule))
    endpoints = sorted({q for left, right, _ in bands for q in (left, right)})
    return {
        'on_open_q_intervals': bands,
        'at_q': [(q, numeric_rule(ceiling_rule(cases, q, alpha), q)) for q in endpoints],
    }, breaks, lines


def verify_faces(cases, alpha, masses, negative, breaks, lines):
    # Оракул перебирает вершины в исходных трех условных вероятностях
    coefficients = {}
    for cap, rows in cases.items():
        coefficients[cap] = []
        for row in rows:
            baseline, affected = row['base_indicators'], row['pair_fractions']
            changes = tuple(m * (f - b) for m, f, b in zip(masses, affected, baseline, strict=True))
            coefficients[cap].append((dot(masses, baseline), changes))
    count = 0
    for q in midpoint_samples(breaks):
        deltas = {line.at(q) for line in lines if 0 <= line.at(q) <= 1}
        rule = numeric_rule(ceiling_rule(cases, q, alpha), q)
        for delta in midpoint_samples(deltas):
            vertices = feasible_vertices(masses, negative, q, delta)
            attainable = {}
            accepted = []
            for cap, rows in cases.items():
                worst = []
                for row, (base, changes) in zip(rows, coefficients[cap], strict=True):
                    if changes not in attainable:
                        attainable[changes] = max(dot(changes, vertex) for vertex in vertices)
                    oracle = base + attainable[changes]
                    surface = min(plane.at(q, delta) for plane in row['planes'])
                    assert surface == oracle, (q, delta, row['origin'], cap, surface, oracle)
                    worst.append(oracle)
                if max(worst) <= alpha:
                    accepted.append(cap)
            selected = next(cap for cap, radius in rule if delta <= radius)
            assert selected == max(accepted)
            count += 1
    return count


def controls(grouped, masses, negative, alpha):
    key = ('kelly', '1/5', 'series')
    cases = grouped[key]
    results = []
    for cap, q, boundary in [(80, Q(1, 20), Q(9, 80)), (60, Q(97, 100), Q(9, 200))]:
        for delta in [boundary - Q(1, 10000), boundary, boundary + Q(1, 10000)]:
            candidates = []
            for row in cases[cap]:
                baseline, affected = row['base_indicators'], row['pair_fractions']
                changes = tuple(m * (f - b) for m, f, b in zip(masses, affected, baseline, strict=True))
                for rates in feasible_vertices(masses, negative, q, delta):
                    risk = dot(masses, baseline) + dot(changes, rates)
                    candidates.append((risk, row['origin'], rates))
            maximum, origin, witness = max(candidates)
            selected = next(n for n, line in ceiling_rule(cases, q, alpha) if delta <= line.at(q))
            assert (maximum <= alpha) == (delta <= boundary)
            assert (maximum == alpha) == (delta == boundary)
            assert selected == (cap if delta <= boundary else 20)
            results.append({'tested_cap_pct': cap, 'q': q, 'delta': delta, 'upper_risk': maximum,
                            'worst_calendar': origin, 'attaining_rates': witness, 'selected_pct': selected})
    return results


def encode(obj):
    if isinstance(obj, Q):
        return str(obj)
    if isinstance(obj, (Line, Plane)):
        return vars(obj)
    raise TypeError(type(obj).__name__)


def calculate():
    grouped, masses, negative, first, alpha, digest = collect_rows()
    surfaces, decisions, checks = {}, {}, {}
    for (method, haircut, family), cases in sorted(grouped.items()):
        key = f'{method}/haircut={haircut}/{family}'
        decision, breaks, lines = decision_map(cases, alpha)
        decisions[key] = decision
        surfaces[key] = dict(sorted(cases.items()))
        checks[key] = verify_faces(cases, alpha, masses, negative, breaks, lines)
    count = sum(len(rows) for cases in grouped.values() for rows in cases.values())
    return {'protocol_sha256': digest, 'regime_masses': masses, 'negative_modes': negative,
            'first_returns': first, 'alpha': alpha, 'risk_surfaces': surfaces, 'common_maxima': decisions,
            'manual_controls': controls(grouped, masses, negative, alpha),
            'verification': {'calendar_method_cap_haircut_family_rows': count,
                             'r27_upper_curves_checked_over_entire_q_domain': 2 * count,
                             'parameter_faces_checked_by_vertex_lp_per_decision': checks}}


def main():
    if not __debug__:
        raise SystemExit('Run without -O to keep the numerical checks enabled')
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = calculate()
    raw = (json.dumps(result, indent=2, ensure_ascii=False, default=encode) + '\n').encode()
    file = HERE / 'result.json'
    if args.check:
        if file.read_bytes() != raw:
            raise SystemExit('result.json differs')
    else:
        file.write_bytes(raw)
    print(json.dumps(result['verification'], sort_keys=True))


if __name__ == '__main__':
    main()
