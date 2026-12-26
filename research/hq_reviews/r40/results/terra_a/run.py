"""Пороги глубины R40 для закрепленного решения 28 февраля"""

import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import solver
import source

CONTEXT = {'actual_depth': 'UNKNOWN', 'actual_first_price': 'UNKNOWN', 'actual_execution': 'UNKNOWN',
           'slippage': 'UNKNOWN', 'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN',
           'FE': 'STOP', 'submission': 'STOP', 'trading': 'STOP', 'transition_2020_03_02': 'STOP',
           'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT',
           'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN'}
THRESHOLD_FIELDS = ('model', 'signal', 'side', 'status', 'reason', 'minimum_usd', 'max_failure_usd', 'guarantee_usd',
                    'actual_depth', 'turnover_usd', 'necessary_bound_usd', 'sufficient_bound_usd', 'prior_r39_status',
                    'origin', 'minimum_lower_usd', 'minimum_upper_usd', 'failure_lower_usd', 'failure_upper_usd',
                    'guarantee_lower_usd', 'guarantee_upper_usd', 'execution', 'authorization')
WITNESS_FIELDS = ('model', 'signal', 'side', 'witness', 'security_id', 'trade_side', 'quantity', 'mark_usd', 'limit_usd',
                  'first_level_shares', 'second_level_shares', 'first_notional_usd', 'loss_usd_exact',
                  'group_notional_usd', 'group_loss_usd_exact', 'group_limit_usd_exact', 'passes',
                  'actual_depth', 'execution', 'authorization')


def usd_cents(value):
    sign = '-' if value < 0 else ''
    value = abs(value)
    return f'{sign}{value // 100}.{value % 100:02d}'


def optional_usd(value, missing='UNKNOWN'):
    return missing if value is None else usd_cents(value)


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n', extrasaction='raise')
        writer.writeheader()
        writer.writerows(rows)


def audit_witness(positions, vector, name, result):
    """Независимо проверить вектор, точную потерю и границу"""
    if set(vector) != {p['security_id'] for p in positions}:
        raise ValueError('witness coverage differs')
    d = turnover = loss = 0
    details = []
    for p in positions:
        q, mark, limit = p['Q'], p['S'], p['L']
        k = vector[p['security_id']]
        if type(k) is not int or not 0 <= k <= q:
            raise ValueError('invalid first-level quantity')
        if p['side'] == 'BUY':
            weight = 10003 * (limit - mark)
        elif p['side'] == 'SELL':
            weight = 9997 * (mark - limit)
        else:
            raise ValueError('invalid witness trade side')
        item_loss = (q - k) * weight
        d += k * mark
        turnover += q * mark
        loss += item_loss
        details.append({'security_id': p['security_id'], 'trade_side': p['side'], 'quantity': q,
                        'mark_usd': usd_cents(mark), 'limit_usd': usd_cents(limit), 'first_level_shares': k,
                        'second_level_shares': q - k, 'first_notional_usd': usd_cents(k * mark),
                        'loss_usd_exact': str(Fraction(item_loss, 1_000_000))})
    passed = loss <= 10 * turnover
    expected = {'minimum': (result['minimum_cents'], True), 'max_failure': (result['max_failure_cents'], False),
                'guarantee': (result['guarantee_cents'], True)}
    if name in expected and (d, passed) != expected[name]:
        raise ValueError('witness does not attain reported threshold')
    if (name in ('ambiguity_pass', 'known_pass') and not passed or
            name in ('ambiguity_fail', 'known_failure') and passed):
        raise ValueError('witness outcome differs')
    if turnover != result['turnover_cents'] or 10 * turnover != result['cap_units']:
        raise ValueError('witness turnover or cap differs')
    for row in details:
        row.update({'group_notional_usd': usd_cents(d), 'group_loss_usd_exact': str(Fraction(loss, 1_000_000)),
                    'group_limit_usd_exact': str(Fraction(10 * turnover, 1_000_000)), 'passes': str(passed).upper(),
                    'actual_depth': 'UNKNOWN', 'execution': 'UNKNOWN', 'authorization': 'NOT_GRANTED'})
    return d, details


def interval_fields(intervals):
    out = {}
    for prefix, key in (('minimum', 'minimum_cents'), ('failure', 'max_failure_cents'), ('guarantee', 'guarantee_cents')):
        bounds = intervals.get(key)
        out[prefix + '_lower_usd'] = optional_usd(bounds[0]) if bounds is not None else 'UNKNOWN'
        out[prefix + '_upper_usd'] = optional_usd(bounds[1]) if bounds is not None else 'UNKNOWN'
    return out


def calculate(root, solve=None):
    """Перенести шесть строк и по одному разу вычислить три группы ALL"""
    _, groups, hashes = source.read_inputs(root)
    solve = solver.solve if solve is None else solve
    thresholds, witnesses, proofs = [], [], {}
    for model in source.MODELS:
        for side in source.SIDES:
            group = groups[(model, side)]
            old, positions, bounds = group['source'], group['positions'], group['bounds']
            identity = {'model': model, 'signal': source.SIGNAL, 'side': side}
            if side != 'ALL':
                minimum, failure, guarantee = (source.exact_cents(old[name], identity)
                                               for name in ('minimum_usd', 'max_failure_usd', 'guarantee_usd'))
                intervals = {'minimum_cents': [minimum, minimum], 'max_failure_cents': [failure, failure],
                             'guarantee_cents': [guarantee, guarantee]}
                result = {'status': 'OK', 'reason': None, 'minimum_cents': minimum, 'max_failure_cents': failure,
                          'guarantee_cents': guarantee, 'intervals': intervals}
                origin = 'TRANSFER_R39'
            else:
                result = solve(positions)
                origin = 'R40_BOUNDED_DP'
                if result['status'] not in ('OK', 'UNKNOWN'):
                    raise ValueError('invalid ALL solver status')
                if result['turnover_cents'] != bounds['turnover_cents'] or result['cap_units'] != 10 * bounds['turnover_cents']:
                    raise ValueError('solver turnover or cap differs')
                proof = result['proof']
                if proof['steps'] > solver.MAX_STEPS:
                    raise ValueError('solver step budget exceeded')
                if result['status'] == 'OK':
                    if proof['estimated_memory_bytes'] > solver.MAX_MEMORY_BYTES:
                        raise ValueError('solver memory budget exceeded')
                    minimum, failure, guarantee = (result[k] for k in ('minimum_cents', 'max_failure_cents', 'guarantee_cents'))
                    if not proof['complete'] or (result['necessary_cents'], result['sufficient_cents']) != (bounds['necessary_cents'], bounds['sufficient_cents']):
                        raise ValueError('completed proof or PLAN bounds differ')
                    if failure is None:
                        if minimum != 0 or guarantee != 0:
                            raise ValueError('all-pass result is inconsistent')
                    elif not (bounds['necessary_cents'] <= minimum <= guarantee <= bounds['turnover_cents'] and
                              failure < bounds['sufficient_cents'] and failure < guarantee):
                        raise ValueError('new thresholds contradict PLAN')
                    if proof.get('method') == 'MONOTONE_QUEUE_BOUNDED_DP':
                        if any(proof[k] != 0 for k in ('pass_after_max_count', 'fail_before_min_count', 'reachable_between_failure_and_prior_count')):
                            raise ValueError('absence-of-better proof failed')
                        if (proof['max_pass_u_cents'], proof['min_fail_u_cents'], proof['prior_reachable_u_cents']) != (
                                bounds['turnover_cents'] - minimum, bounds['turnover_cents'] - failure,
                                bounds['turnover_cents'] - guarantee):
                            raise ValueError('proof extrema differ')
                else:
                    if proof['complete'] or any(result[k] is not None for k in ('minimum_cents', 'max_failure_cents', 'guarantee_cents')):
                        raise ValueError('unknown solver result contains exact thresholds')
                    # Сохраняем более сильные уже доказанные оценки PLAN
                    intervals = {key: None if value is None else list(value) for key, value in result['intervals'].items()}
                    for key in ('minimum_cents', 'guarantee_cents'):
                        if intervals.get(key) is not None:
                            intervals[key][0] = max(intervals[key][0], bounds['necessary_cents'])
                    if intervals.get('max_failure_cents') is not None:
                        intervals['max_failure_cents'][1] = min(intervals['max_failure_cents'][1], bounds['sufficient_cents'] - 1)
                    result['intervals'] = intervals
                observed = {}
                for name, vector in result['vectors'].items():
                    if vector is None:
                        continue
                    observed_d, rows = audit_witness(positions, vector, name, result)
                    observed[name] = observed_d
                    for row in rows:
                        row.update({**identity, 'witness': name})
                    witnesses.extend(rows)
                if result['status'] == 'OK':
                    if 'minimum' not in observed or 'guarantee' not in observed:
                        raise ValueError('missing attainment witness')
                    if result['max_failure_cents'] is not None and 'max_failure' not in observed:
                        raise ValueError('missing failure witness')
                    if ('ambiguity_pass' in observed) != ('ambiguity_fail' in observed) or (
                            'ambiguity_pass' in observed and observed['ambiguity_pass'] != observed['ambiguity_fail']):
                        raise ValueError('ambiguity witness depths differ')
                proofs[model] = proof
            row = {**identity, 'status': result['status'], 'reason': result['reason'] or '',
                   'minimum_usd': optional_usd(result['minimum_cents']),
                   'max_failure_usd': optional_usd(result['max_failure_cents'], 'NOT_APPLICABLE' if result['status'] == 'OK' else 'UNKNOWN'),
                   'guarantee_usd': optional_usd(result['guarantee_cents']), 'actual_depth': 'UNKNOWN',
                   'turnover_usd': usd_cents(bounds['turnover_cents']),
                   'necessary_bound_usd': usd_cents(bounds['necessary_cents']),
                   'sufficient_bound_usd': usd_cents(bounds['sufficient_cents']),
                   'prior_r39_status': old['status'], 'origin': origin, 'execution': 'UNKNOWN', 'authorization': 'NOT_GRANTED'}
            row.update(interval_fields(result['intervals']))
            thresholds.append({field: str(row[field]) for field in THRESHOLD_FIELDS})
    return thresholds, witnesses, proofs, hashes


def main(root, output):
    output = Path(output)
    output.mkdir()
    try:
        thresholds, witnesses, proofs, hashes = calculate(root)
    except (source.Stop, ValueError, AssertionError) as error:
        info = {**CONTEXT, 'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {}),
                'decision': 'R39_FIXED_28FEB', 'action': 'inspect_input_or_calculation'}
        (output / 'status.json').write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        return 2
    write_csv(output / 'thresholds.csv', thresholds, THRESHOLD_FIELDS)
    write_csv(output / 'witnesses.csv', witnesses, WITNESS_FIELDS)
    (output / 'proofs.json').write_text(json.dumps(proofs, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': digest} for path, digest in sorted(hashes.items())], ('path', 'sha256'))
    role_path = Path(__file__).resolve().parent
    names = ('source.py', 'solver.py', 'run.py', 'test_source.py', 'test_solver.py', 'test_run.py')
    write_csv(output / 'code_hashes.csv', [{'path': 'research/hq_reviews/r40/results/terra_a/' + name,
                                            'sha256': hashlib.sha256((role_path / name).read_bytes()).hexdigest()}
                                           for name in names], ('path', 'sha256'))
    unknown = sum(row['status'] == 'UNKNOWN' for row in thresholds)
    info = {**CONTEXT, 'status': 'PARTIAL' if unknown else 'OK',
            'base_commit': '8e028011d551926e65d170890d4504dc8846674e', 'decision': 'R39_FIXED_28FEB',
            'decision_rows': 59, 'nonzero_rows': 41, 'threshold_rows': len(thresholds), 'unknown_threshold_groups': unknown,
            'transferred_r39_groups': sum(row['origin'] == 'TRANSFER_R39' for row in thresholds),
            'new_all_groups': sum(row['origin'] == 'R40_BOUNDED_DP' for row in thresholds),
            'witness_security_rows': len(witnesses), 'fee_bps': 3, 'loss_cap_bps': 10,
            'loss_reference': 'ALL_AT_SIGNAL_MARK_INCLUDING_FEE', 'depth_basis': 'FIRST_LEVEL_SHARES_TIMES_MARK',
            'guarantee': 'FIRST_ATTAINABLE_DEPTH_ABOVE_MAX_FAILURE', 'steps_per_group_limit': solver.MAX_STEPS,
            'memory_per_group_limit_bytes': solver.MAX_MEMORY_BYTES}
    (output / 'status.json').write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
