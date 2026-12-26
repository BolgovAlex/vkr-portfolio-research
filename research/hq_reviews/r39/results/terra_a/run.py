"""Условные пороги глубины R39 для переданного полного пакета"""

import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import depth
import source


SIDES = ('BUY', 'SELL', 'ALL')
CONTEXT = {'actual_depth': 'UNKNOWN', 'actual_first_price': 'UNKNOWN', 'actual_execution': 'UNKNOWN',
           'slippage': 'UNKNOWN', 'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN',
           'FE': 'STOP', 'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT',
           'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN'}
SUMMARY_FIELDS = ('model', 'signal', 'side', 'turnover_usd', 'minimum_usd', 'guarantee_usd', 'actual_depth',
                  'status', 'reason', 'criterion_status', 'max_failure_usd', 'ambiguity_status',
                  'first_price', 'second_price', 'fee_bps', 'loss_cap_bps', 'fee_basis',
                  'execution', 'actual_first_price', 'slippage', 'authorization', 'package',
                  'left_states', 'right_states', 'half_state_budget', 'ambiguity_pair_budget',
                  'ambiguity_depth_work_budget', 'ambiguity_depth_work_estimate', 'method', 'compl_work',
                  'compl_budget', 'compl_depth_budget')
ROW_FIELDS = ('model', 'signal', 'security_id', 'active', 'held_shares', 'cash_limited_signed', 'after_shares',
              'side', 'mark_usd', 'limit_usd', 'authorization', 'package')
WITNESS_FIELDS = ('model', 'signal', 'side', 'witness', 'security_id', 'trade_side', 'quantity', 'mark_usd',
                  'limit_usd', 'first_level_shares', 'second_level_shares', 'first_notional_usd',
                  'loss_usd_exact', 'group_notional_usd', 'group_loss_usd_exact', 'group_limit_usd_exact',
                  'passes', 'actual_depth', 'execution', 'authorization', 'package')


def usd_cents(value):
    sign = '-' if value < 0 else ''
    absolute = abs(value)
    return f'{sign}{absolute // 100}.{absolute % 100:02d}'


def usd_fraction(cents):
    return str(Fraction(cents) / 100)


def display_bound(value, status, *, missing='NO_FAILURE'):
    if status == 'NOT_APPLICABLE':
        return 'NOT_APPLICABLE'
    if status == 'UNKNOWN':
        return 'UNKNOWN'
    return missing if value is None else usd_cents(value)


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n', extrasaction='raise')
        writer.writeheader()
        writer.writerows(rows)


def audit_witness(positions, vector, name, result, net):
    """Независимо проверить полный вектор, деньги, границу и сторону"""
    keys = {p['security_id'] for p in positions}
    if set(vector) != keys:
        raise ValueError('witness coverage differs')
    actual_d, loss_cents, turnover = 0, Fraction(0), 0
    rows = []
    for p in positions:
        k, q, mark, limit = vector[p['security_id']], p['Q'], p['S'], p['L']
        if type(k) is not int or not 0 <= k <= q:
            raise ValueError('witness has invalid first-level quantity')
        mark_gross, split_gross = q * mark, k * mark + (q - k) * limit
        if p['side'] == 'BUY':
            at_mark = (2 - net) * mark_gross
            at_split = (2 - net) * split_gross
            loss = at_split - at_mark
        elif p['side'] == 'SELL':
            at_mark = net * mark_gross
            at_split = net * split_gross
            loss = at_mark - at_split
        else:
            raise ValueError('witness side differs')
        actual_d += k * mark
        turnover += mark_gross
        loss_cents += loss
        rows.append({'security_id': p['security_id'], 'trade_side': p['side'], 'quantity': q,
                     'mark_usd': usd_cents(mark), 'limit_usd': usd_cents(limit), 'first_level_shares': k,
                     'second_level_shares': q - k, 'first_notional_usd': usd_cents(k * mark),
                     'loss_usd_exact': usd_fraction(loss)})
    limit_cents = Fraction(turnover, 1000)
    passed = loss_cents <= limit_cents
    expected = {'minimum': (result['min_depth_cents'], True), 'max_failure': (result['max_failure_cents'], False),
                'guarantee': (result['guarantee_cents'], True)}
    if name in expected and (actual_d, passed) != expected[name]:
        raise ValueError('witness boundary differs')
    if name == 'ambiguity_pass' and not passed or name == 'ambiguity_fail' and passed:
        raise ValueError('ambiguity witness has wrong outcome')
    if turnover != result['turnover_cents'] or 10000 * loss_cents != int(10000 * loss_cents):
        raise ValueError('witness loss or turnover differs')
    for row in rows:
        row.update({'group_notional_usd': usd_cents(actual_d), 'group_loss_usd_exact': usd_fraction(loss_cents),
                    'group_limit_usd_exact': usd_fraction(limit_cents), 'passes': str(passed).upper(),
                    'actual_depth': 'UNKNOWN', 'execution': 'UNKNOWN', 'authorization': 'NOT_GRANTED',
                    'package': 'INPUT_ROWS'})
    return actual_d, rows


def calculate(root, rows, locked=None):
    """Выполнить один условный расчет и вернуть строки, векторы и хеши"""
    locked = locked or source.Locked(root)
    before, net = source.load_context(locked)
    package = source.prepare_rows(before, rows)
    details = [{'model': r['model'], 'signal': r['signal'], 'security_id': r['security_id'],
                'active': str(r['active']).upper(), 'held_shares': r['held'], 'cash_limited_signed': r['change'],
                'after_shares': r['after'], 'side': r['side'], 'mark_usd': usd_cents(r['mark']),
                'limit_usd': usd_cents(r['limit']) if r['limit'] is not None else 'NOT_APPLICABLE',
                'authorization': 'NOT_GRANTED', 'package': 'INPUT_ROWS'} for r in package]
    summaries, witnesses = [], []
    for model in source.MODELS:
        for side in SIDES:
            positions = source.group_rows(package, model, side)
            result = depth.analyze(positions, net)
            status = result['status']
            if status not in ('OK', 'NOT_APPLICABLE', 'UNKNOWN'):
                raise ValueError('unrecognized depth status')
            if result['turnover_cents'] != sum(p['Q'] * p['S'] for p in positions):
                raise ValueError('turnover differs')
            summary = {'model': model, 'signal': source.SIGNAL, 'side': side,
                       'turnover_usd': usd_cents(result['turnover_cents']),
                       'minimum_usd': display_bound(result['min_depth_cents'], status),
                       'guarantee_usd': display_bound(result['guarantee_cents'], status),
                       'actual_depth': 'UNKNOWN', 'status': status, 'reason': result['reason'] or '',
                       'criterion_status': 'NOT_APPLICABLE' if status == 'NOT_APPLICABLE' else 'APPLICABLE',
                       'max_failure_usd': display_bound(result['max_failure_cents'], status),
                       'ambiguity_status': result['ambiguity_status'], 'first_price': 'SIGNAL_MARK',
                       'second_price': 'SIDE_LIMIT', 'fee_bps': 3, 'loss_cap_bps': 10,
                       'fee_basis': 'ACTUAL_SPLIT_NOTIONAL', 'execution': 'UNKNOWN', 'actual_first_price': 'UNKNOWN',
                       'slippage': 'UNKNOWN', 'authorization': 'NOT_GRANTED', 'package': 'INPUT_ROWS',
                       'left_states': '' if result['left_states'] is None else result['left_states'],
                       'right_states': '' if result['right_states'] is None else result['right_states'],
                       'half_state_budget': result['half_state_budget'], 'ambiguity_pair_budget': result['ambiguity_pair_budget'],
                       'ambiguity_depth_work_budget': result['ambiguity_depth_work_budget'],
                       'ambiguity_depth_work_estimate': '' if result['ambiguity_depth_work_estimate'] is None else result['ambiguity_depth_work_estimate'],
                       'method': result['method'], 'compl_work': result['compl_work'],
                       'compl_budget': result['compl_budget'], 'compl_depth_budget': result['compl_depth_budget']}
            if status == 'OK':
                depths = {}
                for name, vector in result['vectors'].items():
                    if vector is None:
                        continue
                    observed_d, audit_rows = audit_witness(positions, vector, name, result, net)
                    depths[name] = observed_d
                    for row in audit_rows:
                        row.update({'model': model, 'signal': source.SIGNAL, 'side': side, 'witness': name})
                    witnesses.extend(audit_rows)
                if 'minimum' not in depths or 'guarantee' not in depths:
                    raise ValueError('missing boundary witnesses')
                if result['max_failure_cents'] is not None and 'max_failure' not in depths:
                    raise ValueError('missing failure witness')
                if result['ambiguity_status'] == 'FOUND':
                    if depths.get('ambiguity_pass') is None or depths.get('ambiguity_pass') != depths.get('ambiguity_fail'):
                        raise ValueError('unequal ambiguity depths')
                elif 'ambiguity_pass' in depths or 'ambiguity_fail' in depths:
                    raise ValueError('unclaimed ambiguity witness')
            elif result['vectors'] or any(result[k] is not None for k in ('min_depth_cents', 'max_failure_cents', 'guarantee_cents')):
                raise ValueError('non-result contains asserted bounds')
            summaries.append({field: str(summary[field]) for field in SUMMARY_FIELDS})
    return summaries, details, witnesses, dict(locked.used)


def evaluate(root, rows):
    """Интерфейс штаба для любого полного пакета закрепленного среза"""
    return calculate(root, rows)[0]


def main(root, output):
    output = Path(output)
    output.mkdir()
    try:
        locked = source.Locked(root)
        rows = source.csv_rows(locked.read(source.TRIAL), source.TRIAL_FIELDS)
        summaries, details, witnesses, hashes = calculate(root, rows, locked)
    except (source.Stop, ValueError) as error:
        info = {**CONTEXT, 'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {}),
                'package': 'CONTROL_TEST', 'action': 'inspect_input_or_calculation'}
        (output / 'status.json').write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        return 2
    write_csv(output / 'summary.csv', summaries, SUMMARY_FIELDS)
    write_csv(output / 'rows.csv', details, ROW_FIELDS)
    write_csv(output / 'witnesses.csv', witnesses, WITNESS_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': digest} for path, digest in sorted(hashes.items())], ('path', 'sha256'))
    role_path = Path(__file__).resolve().parent
    names = ('source.py', 'depth.py', 'run.py', 'test_source.py', 'test_depth.py', 'test_run.py')
    write_csv(output / 'code_hashes.csv', [{'path': 'research/hq_reviews/r39/results/terra_a/' + name,
                                            'sha256': hashlib.sha256((role_path / name).read_bytes()).hexdigest()}
                                           for name in names], ('path', 'sha256'))
    counts = {key: sum(row['status'] == key for row in summaries) for key in ('OK', 'NOT_APPLICABLE', 'UNKNOWN')}
    ambiguity_unknown = sum(row['ambiguity_status'] == 'UNKNOWN' for row in summaries)
    info = {**CONTEXT, 'status': 'PARTIAL' if counts['UNKNOWN'] or ambiguity_unknown else 'OK',
            'base_commit': '33f06841a1f58e664e2125ec1ac8683687558125', 'package': 'CONTROL_TEST',
            'package_is_optimization_result': False, 'summary_rows': len(summaries), 'input_rows': len(details),
            'zero_rows_preserved': sum(row['side'] == 'ZERO' for row in details), 'witness_security_rows': len(witnesses),
            'group_status_counts': counts, 'ambiguity_unknown_groups': ambiguity_unknown, 'fee_bps': 3, 'loss_cap_bps': 10,
            'loss_reference': 'ALL_AT_SIGNAL_MARK_INCLUDING_FEE', 'depth_basis': 'FIRST_LEVEL_SHARES_TIMES_MARK',
            'guarantee': 'FIRST_ATTAINABLE_DEPTH_ABOVE_MAX_FAILURE'}
    (output / 'status.json').write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
