"""Exact sensitivity of Kelly-cap boundaries to terminal mark error."""

from fractions import Fraction as Q
from hashlib import sha256
from itertools import pairwise, product
import gzip
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
INFORMATION = HERE.parent
ANNUAL = INFORMATION.parent
REPO = ANNUAL.parents[2]
PROTOCOL = json.loads((HERE / 'protocol.json').read_text())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load_source_module():
    sys.path.extend((str(INFORMATION), str(INFORMATION / 'within_sign')))
    path = INFORMATION / 'continuous_haircut' / 'run.py'
    spec = importlib.util.spec_from_file_location('continuous_haircut_frozen', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_sources():
    for relative, expected in PROTOCOL['source_hashes_relative_to_annual_joint_caps'].items():
        path = ANNUAL / relative
        actual = digest(path)
        if actual != expected:
            raise ValueError(f'Source hash differs: {relative}')
    terminal_protocol = json.loads((INFORMATION / 'terminal_mark_accuracy' / 'protocol.json').read_text())
    for relative, expected in terminal_protocol['sha256_relative_to_annual_joint_caps'].items():
        if digest(ANNUAL / relative) != expected:
            raise ValueError(f'Terminal-mark input hash differs: {relative}')
    continuous_protocol = json.loads((INFORMATION / 'continuous_haircut' / 'protocol.json').read_text())
    for relative, expected in continuous_protocol['sha256_relative_to_annual_joint_caps'].items():
        if digest(ANNUAL / relative) != expected:
            raise ValueError(f'Continuous-haircut input hash differs: {relative}')
    for source_dir in ('continuous_haircut', 'terminal_mark_accuracy'):
        source_protocol = json.loads((INFORMATION / source_dir / 'protocol.json').read_text())
        source_result = json.loads((INFORMATION / source_dir / 'result.json').read_text())
        if source_result['protocol_sha256'] != sha256((INFORMATION / source_dir / 'protocol.json').read_bytes()).hexdigest():
            raise ValueError(f'{source_dir} result does not match its protocol')
        if source_dir == 'terminal_mark_accuracy':
            for name, expected in source_result['frozen_file_sha256'].items():
                if digest(INFORMATION / source_dir / name) != expected:
                    raise ValueError(f'{source_dir} frozen file differs: {name}')
    return terminal_protocol, json.loads((INFORMATION / 'terminal_mark_accuracy' / 'result.json').read_text())


def upper_risks(ch, accounts, h, limit, members, masses, negative, q, delta, vertices):
    risks = {}
    for key, leaves in accounts.items():
        exceeds = {leaf: int(loss + h * retained > limit)
                   for leaf, (loss, retained) in leaves.items()}
        baseline = tuple(exceeds[i, 'base'] for i in range(3))
        affected = tuple(Q(sum(exceeds[i, case] for case in members), len(members)) for i in range(3))
        risk = min(plane.at(q, delta) for plane in ch.risk_planes(masses, baseline, affected, negative))
        by_vertex = max(ch.dot(masses, baseline) + ch.dot(tuple(m * (f - b) for m, f, b in zip(masses, affected, baseline, strict=True)), law)
                        for law in vertices)
        if risk != by_vertex:
            raise ValueError(f'Risk-plane and vertex calculations differ at {key}, h={h}')
        risks[key] = risk
    return risks


def observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, h):
    q, delta, cap = Q(control['q']), Q(control['delta']), int(control['cap_pct'])
    accounts = {
        (origin, cap): ch.terminal_accounts(reports[origin], f'{STUDY["profile"]}/{control["method"]}/{cap}', ('base', *members))
        for origin in origins
    }
    vertices = ch.feasible_vertices(masses, negative, q, delta)
    by_calendar = upper_risks(ch, accounts, h, limit, members, masses, negative, q, delta, vertices)
    return max(by_calendar.values()), {origin: by_calendar[(origin, cap)] for origin in origins}

def haircut_boundary(ch, reports, control, members, masses, negative, origins, limit, alpha):
    method = control['method']
    q, delta, cap = Q(control['q']), Q(control['delta']), int(control['cap_pct'])
    accounts = {
        origin: ch.terminal_accounts(reports[origin], f'{STUDY["profile"]}/{method}/{cap}', ('base', *members))
        for origin in origins
    }
    events = sorted({Q(0), Q(1), *(crossing for origin, origin_accounts in accounts.items()
                     for crossing in ch.crossing_books({(origin, cap): origin_accounts}, limit, Q(0), Q(1)))})
    vertices = ch.feasible_vertices(masses, negative, q, delta)

    def evaluate(h):
        selected = {(origin, cap): account for origin, account in accounts.items()}
        return upper_risks(ch, selected, h, limit, members, masses, negative, q, delta, vertices)

    points = []
    for index, boundary in enumerate(events):
        at_risk = evaluate(boundary)
        next_boundary = events[index + 1] if index + 1 < len(events) else boundary
        if boundary < next_boundary:
            right_risk = evaluate((boundary + next_boundary) / 2)
            if any(right_risk[key] < at_risk[key] for key in at_risk):
                raise ValueError(f'Risk falls immediately after crossing {boundary}')
            if max(right_risk.values()) > alpha:
                if max(at_risk.values()) > alpha:
                    raise ValueError(f'Strict-event equality failed at boundary {boundary}')
                points.append({'h_star': boundary, 'risk_at_h_star_by_calendar': {origin: at_risk[(origin, cap)] for origin in origins},
                               'risk_immediately_after_by_calendar': {origin: right_risk[(origin, cap)] for origin in origins},
                               'post_boundary_probe_h': (boundary + next_boundary) / 2,
                               'next_book_event': next_boundary})
                break
    if not points:
        return {'h_star': None, 'risk_domain': '[0,1]', 'reason': 'No failing interval through complete writeoff'}
    return points[0]


def passing(risks, alpha, caps, origins):
    maxima = {str(cap): max(risks[(origin, cap)] for origin in origins) for cap in caps}
    accepted = [cap for cap in caps if Q(maxima[str(cap)]) <= alpha]
    return maxima, accepted, max(accepted, default=None)


def calculate():
    global STUDY
    frozen_protocol = (HERE / 'protocol.json').read_bytes()
    _, terminal_result = verify_sources()
    continuous_result = json.loads((INFORMATION / 'continuous_haircut' / 'result.json').read_text())
    ch = load_source_module()
    base_protocol = json.loads((ANNUAL / 'protocol.json').read_text())
    STUDY = json.loads((INFORMATION / 'protocol.json').read_text())
    calibration = json.loads((ANNUAL / 'calibration.json').read_text())
    by_sign, _ = ch.partitions(calibration)
    negative = tuple(by_sign['first_sign']['negative'])
    masses = tuple(Q(row['weight']) for row in sorted(calibration['regimes'], key=lambda row: row['id']))
    if sorted(masses) == [] or sum(masses) != 1:
        raise ValueError('Regime masses are incomplete')
    raw_reports = {base_protocol['origin']: gzip.decompress((ANNUAL / 'paths.json.gz').read_bytes()),
                   **json.loads(gzip.decompress((ANNUAL / 'transfer' / 'paths.json.gz').read_bytes()))}
    reports = {origin: json.loads(raw) if isinstance(raw, (bytes, str)) else raw for origin, raw in raw_reports.items()}
    origins = tuple(sorted(reports))
    if list(origins) != STUDY['calendar_origins']:
        raise ValueError('Calendar-origin set differs from frozen R28 controls')
    limit, alpha = Q(STUDY['loss_event_strictly_greater_than_usd']), Q(STUDY['maximum_exceedance_probability'])
    caps = tuple(STUDY['ceiling_percent'])
    haircut20 = Q(1, 5)
    epsilons = tuple(Q(x) for x in PROTOCOL['price_error_fraction'])
    controls_out = []
    all_controls_at_20 = []
    mark_source_checks = 0

    for control in PROTOCOL['controls']:
        q, delta = Q(control['q']), Q(control['delta'])
        members = base_protocol['families'][control['family']]
        boundary = haircut_boundary(ch, reports, control, members, masses, negative, origins, limit, alpha)
        h_star = boundary['h_star']
        band = []
        if h_star is not None:
            for eps in epsilons:
                all_pass = (h_star - eps) / (1 - eps)
                some_pass = (h_star + eps) / (1 + eps)
                adverse_at_all_edge = all_pass + (1 - all_pass) * eps
                favorable_at_some_edge = some_pass - (1 - some_pass) * eps
                if adverse_at_all_edge != h_star or favorable_at_some_edge != h_star:
                    raise ValueError(f'Boundary substitution differs for {control["id"]}, eps={eps}')
                middle = (all_pass + some_pass) / 2
                above = some_pass + (1 - some_pass) / 10
                low_adverse_risk, low_adverse_by_calendar = observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, adverse_at_all_edge)
                middle_adverse_eff = middle + (1 - middle) * eps
                middle_favorable_eff = middle - (1 - middle) * eps
                middle_adverse_risk, middle_adverse_by_calendar = observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, middle_adverse_eff)
                middle_favorable_risk, middle_favorable_by_calendar = observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, middle_favorable_eff)
                some_edge_favorable_risk, some_edge_favorable_by_calendar = observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, favorable_at_some_edge)
                above_favorable_eff = above - (1 - above) * eps
                above_adverse_eff = above + (1 - above) * eps
                above_favorable_risk, above_favorable_by_calendar = observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, above_favorable_eff)
                above_adverse_risk, above_adverse_by_calendar = observed_cap_risk(ch, reports, control, members, masses, negative, origins, limit, above_adverse_eff)
                if not (low_adverse_risk <= alpha and middle_favorable_risk <= alpha < middle_adverse_risk
                        and some_edge_favorable_risk <= alpha and above_favorable_risk > alpha and above_adverse_risk > alpha):
                    raise ValueError(f'Price-uncertainty regions do not match exact boundary for {control["id"]}, eps={eps}')
                band.append({'epsilon': eps, 'epsilon_bps': int(eps * 10000),
                             'all_price_pass_through_h': all_pass,
                             'some_price_pass_through_h': some_pass,
                             'substitution_check': {'adverse_h_eff_at_first_edge': adverse_at_all_edge,
                                                    'favorable_h_eff_at_second_edge': favorable_at_some_edge,
                                                    'both_equal_h_star': True},
                             'risk_region_checks': {
                                 'at_first_edge_adverse': {'risk_by_calendar': low_adverse_by_calendar, 'passes': low_adverse_risk <= alpha},
                                 'between_edges_midpoint': {'actual_h': middle,
                                     'favorable_h_eff': middle_favorable_eff, 'favorable_risk_by_calendar': middle_favorable_by_calendar,
                                     'adverse_h_eff': middle_adverse_eff, 'adverse_risk_by_calendar': middle_adverse_by_calendar,
                                     'favorable_passes_adverse_fails': True},
                                 'at_second_edge_favorable': {'risk_by_calendar': some_edge_favorable_by_calendar, 'passes': some_edge_favorable_risk <= alpha},
                                 'above_second_edge': {'actual_h': above,
                                     'favorable_h_eff': above_favorable_eff, 'favorable_risk_by_calendar': above_favorable_by_calendar,
                                     'adverse_h_eff': above_adverse_eff, 'adverse_risk_by_calendar': above_adverse_by_calendar,
                                     'no_price_passes': True}}})

        case_risks = []
        for eps in (Q(0), *epsilons):
            for direction, label in ((0, 'baseline'), (1, 'adverse_lower_terminal_mark'), (-1, 'favorable_higher_terminal_mark')):
                if direction == 0 and eps != 0:
                    continue
                if direction != 0 and eps == 0:
                    continue
                h_eff = haircut20 + direction * (1 - haircut20) * eps
                accounts = {}
                vertices = ch.feasible_vertices(masses, negative, q, delta)
                for cap in caps:
                    for origin in origins:
                        accounts[(origin, cap)] = ch.terminal_accounts(reports[origin], f'{STUDY["profile"]}/{control["method"]}/{cap}', ('base', *members))
                risks = upper_risks(ch, accounts, h_eff, limit, members, masses, negative, q, delta, vertices)
                maxima, accepted, selected = passing(risks, alpha, caps, origins)
                calendar_risks = [
                    {'origin': origin, 'cap_pct': cap, 'risk': str(risks[(origin, cap)])}
                    for origin in origins for cap in caps
                ]
                case_risks.append({'epsilon': eps, 'direction': label, 'effective_haircut': h_eff,
                                   'calendar_cap_upper_risk': calendar_risks,
                                   'worst_upper_risk_by_cap': maxima, 'passing_caps_pct': accepted,
                                   'selected_pct': selected})
                if control['check_mark_source']:
                    expected = next(row for row in terminal_result['scenarios']
                                    if row['method'] == control['method'] and row['family'] == control['family']
                                    and row['q'] == str(q) and row['delta'] == str(delta)
                                    and row['haircut'] == str(haircut20) and row['epsilon'] == str(eps)
                                    and row['scenario'] == label)
                    if (calendar_risks != expected['calendar_cap_upper_risk']
                            or {key: str(value) for key, value in maxima.items()} != expected['worst_upper_risk_by_cap']
                            or accepted != expected['passing_caps_pct'] or selected != expected['selected_pct']):
                        raise ValueError(f'Terminal-mark accepted endpoint mismatch for {control["id"]}, eps={eps}, {label}')
                    mark_source_checks += len(calendar_risks)
        controls_out.append({'control': control, 'h_star': h_star, 'boundary_checks': boundary,
                             'price_error_bands': band, 'risks_at_haircut_20_percent': case_risks})
        all_controls_at_20.append({'control_id': control['id'], 'decisions_unchanged_for_all_eps': len({tuple(row['passing_caps_pct']) for row in case_risks}) == 1,
                                   'selected_unchanged_for_all_eps': len({row['selected_pct'] for row in case_risks}) == 1,
                                   'passing_caps_pct': case_risks[0]['passing_caps_pct'],
                                   'selected_pct': case_risks[0]['selected_pct']})

    continuous_checks = []
    continuous_endpoint_checks = 0
    for row in controls_out:
        control = row['control']
        matches = [item for item in continuous_result['comparisons']
                   if item['method'] == control['method'] and item['family'] == control['family']
                   and str(item['q']) == control['q'] and str(item['delta']) == control['delta']]
        if not matches:
            if control['source'].startswith('continuous_haircut'):
                raise ValueError(f'Expected continuous-haircut control missing: {control["id"]}')
            continuous_checks.append({'control_id': control['id'], 'direct_continuous_control': False,
                                      'source_note': control['source']})
            continue
        phases = matches[0]['phases']
        for scenario in row['risks_at_haircut_20_percent']:
            effective = scenario['effective_haircut']
            if not Q(0) <= effective <= haircut20:
                continue
            phase = next(
                item for item in phases
                if (Q(item['from']) < effective or (item['from_inclusive'] and Q(item['from']) == effective))
                and effective <= Q(item['through'])
            )
            if (scenario['passing_caps_pct'] != phase['admission']['passing_caps_pct']
                    or scenario['selected_pct'] != phase['admission']['selected_pct']):
                raise ValueError(f'Continuous-haircut endpoint differs: {control["id"]}, h={effective}')
            continuous_endpoint_checks += 1
        cap = int(control['cap_pct'])
        h_star = row['h_star']
        failing = [phase for phase in phases if cap not in phase['admission']['passing_caps_pct']]
        if failing:
            first = failing[0]
            if h_star <= Q(1, 5):
                previous = phases[phases.index(first) - 1]
                if Q(previous['through']) != h_star or Q(first['from']) != h_star:
                    raise ValueError(f'Continuous-haircut first boundary differs: {control["id"]}')
                continuous_checks.append({'control_id': control['id'], 'direct_continuous_control': True,
                                          'continuous_boundary_matches': True})
            else:
                raise ValueError(f'Unexpected in-domain continuous failure for {control["id"]}')
        else:
            if h_star <= Q(1, 5) or Q(phases[-1]['through']) != Q(1, 5):
                raise ValueError(f'Continuous source does not cover the claimed boundary for {control["id"]}')
            continuous_checks.append({'control_id': control['id'], 'direct_continuous_control': True,
                                      'continuous_domain_ends_before_h_star': True})

    return {'protocol_sha256': sha256(frozen_protocol).hexdigest(),
            'run_source_sha256': digest(HERE / 'run.py'),
            'source_sha256': PROTOCOL['source_hashes_relative_to_annual_joint_caps'],
            'controls': controls_out,
            'continuous_haircut_crosschecks': continuous_checks,
            'haircut_20_percent_summary': all_controls_at_20,
            'verification': {'controls': len(controls_out), 'source_hashes': len(PROTOCOL['source_hashes_relative_to_annual_joint_caps']),
                             'all_upstream_hashes_checked': True, 'haircut_event_domain': '[0,1]',
                             'at_20_percent_epsilon_scenarios_checked': sum(len(row['risks_at_haircut_20_percent']) for row in controls_out),
                             'calendar_cap_risks_crosschecked_against_terminal_mark_accuracy': mark_source_checks,
                             'effective_haircut_admissions_crosschecked_against_continuous_haircut': continuous_endpoint_checks,
                             'strict_equalities_verified_at_h_star': True}}


def main():
    if not __debug__:
        raise SystemExit('Run without -O to retain exact arithmetic checks')
    from argparse import ArgumentParser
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
