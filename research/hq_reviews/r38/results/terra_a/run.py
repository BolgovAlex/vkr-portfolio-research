"""R38 Terra A: точное условное сравнение трех альтернативных книг"""

import csv
import hashlib
import itertools
import json
import sys
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader
import pairwise

NET = Fraction(9997, 10000)
MODELS = (('H', 'B'), ('H', 'M'), ('B', 'M'))
SCENARIOS = ('AT', 'BELOW', 'ABOVE')
MODES = ('COMMON', 'INDEPENDENT')


def usd_exact(cents):
    return str(Fraction(cents, 100))


def usd_rounded(cents):
    value = Fraction(cents, 100)
    with localcontext() as ctx:
        ctx.prec = max(50, len(str(abs(value.numerator))) + len(str(value.denominator)) + 12)
        return str((Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal('0.000001')))


def fmt(value):
    return '' if value is None else str(value)


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n', extrasaction='raise')
        writer.writeheader()
        writer.writerows(rows)


def witness_rows(a, b, mode, cap, witness, kind, scenario, references):
    """Независимо пересчитать все вклады, глубину, ограничения и пороги R37"""
    positions_a = {p['security_id']: p for p in a['positions']}
    positions_b = {p['security_id']: p for p in b['positions']}
    ids = sorted(positions_a.keys() | positions_b.keys())
    if set(witness['k_a']) != set(ids) or set(witness['k_b']) != set(ids):
        raise ValueError('witness coverage differs')
    contributions = []
    loss_a = loss_b = Fraction(0)
    d_a = d_b = mark_a = mark_b = 0
    personal_a = personal_b = True
    for sid in ids:
        pa, pb = positions_a.get(sid), positions_b.get(sid)
        p = pa or pb
        qa, qb = pa['Q'] if pa else 0, pb['Q'] if pb else 0
        ka, kb = witness['k_a'][sid], witness['k_b'][sid]
        if type(ka) is not int or type(kb) is not int or not (0 <= ka <= qa and 0 <= kb <= qb):
            raise ValueError('witness has invalid filled quantities')
        if mode == 'COMMON':
            depth = witness['depth'][sid]
            if type(depth) is not int or not (0 <= depth <= max(qa, qb)) or (ka, kb) != (min(depth, qa), min(depth, qb)):
                raise ValueError('witness violates common depth')
            da = db = ''
        else:
            depth, da, db = '', witness['depth_a'][sid], witness['depth_b'][sid]
            if (da, db) != (ka, kb):
                raise ValueError('witness violates independent depth')
        gross_a = ka * p['P'] + (qa - ka) * p['L']
        gross_b = kb * p['P'] + (qb - kb) * p['L']
        item_a = Fraction(qa * p['S']) - NET * gross_a
        item_b = Fraction(qb * p['S']) - NET * gross_b
        item = witness['per_security'][sid]
        expected = {'Q_a': qa, 'Q_b': qb, 'S': p['S'], 'L': p['L'], 'P': p['P'], 'k_a': ka, 'k_b': kb,
                    'gross_a_cents': gross_a, 'gross_b_cents': gross_b, 'net_a_cents': NET * gross_a,
                    'net_b_cents': NET * gross_b, 'loss_a_cents': item_a, 'loss_b_cents': item_b,
                    'delta_adjustment_cents': item_b - item_a}
        if item != expected:
            raise ValueError('witness per-security arithmetic differs')
        loss_a += item_a
        loss_b += item_b
        mark_a += qa * p['S']
        mark_b += qb * p['S']
        d_a += ka * p['S']
        d_b += kb * p['S']
        if qa:
            personal_a &= item_a <= Fraction(qa * p['S'], 1000)
        if qb:
            personal_b &= item_b <= Fraction(qb * p['S'], 1000)
        contributions.append({'security_id': sid, 'symbol': p['symbol'], 'q_a': qa, 'q_b': qb,
                              'signal_cents': p['S'], 'limit_cents': p['L'], 'first_price_cents': p['P'],
                              'common_depth_shares': depth, 'independent_depth_a_shares': da,
                              'independent_depth_b_shares': db, 'first_price_qty_a': ka, 'first_price_qty_b': kb,
                              'loss_a_usd_exact': usd_exact(item_a), 'loss_b_usd_exact': usd_exact(item_b),
                              'delta_adjustment_usd_exact': usd_exact(item_b - item_a)})
    delta = a['nav_cents'] - b['nav_cents'] - loss_a + loss_b
    if (loss_a, loss_b, delta) != (witness['loss_a_cents'], witness['loss_b_cents'], witness['delta_cents']):
        raise ValueError('witness total arithmetic differs')
    book_a, book_b = loss_a <= Fraction(mark_a, 1000), loss_b <= Fraction(mark_b, 1000)
    if cap and not (book_a and book_b):
        raise ValueError('witness violates one of the loss caps')
    checks = {}
    for model, depth, book_pass, personal_pass in ((a['model'], d_a, book_a, personal_a), (b['model'], d_b, book_b, personal_b)):
        for criterion, passed in (('BOOK', book_pass), ('PERSONAL', personal_pass)):
            ref = references[(model, scenario, criterion)]
            if (depth < ref['min_cents'] and passed) or (depth >= ref['guarantee_cents'] and not passed):
                raise ValueError('witness contradicts an R37 threshold')
            checks[(model, criterion)] = (depth, passed, ref)
    for row in contributions:
        row.update({'pair': a['model'] + '-' + b['model'], 'scenario': scenario, 'mode': mode, 'cap': str(cap).upper(),
                    'witness': kind, 'delta_usd_exact': usd_exact(delta),
                    'book_loss_a_usd_exact': usd_exact(loss_a), 'book_loss_b_usd_exact': usd_exact(loss_b),
                    'exit_mark_a_usd_exact': usd_exact(mark_a), 'exit_mark_b_usd_exact': usd_exact(mark_b),
                    'first_notional_a_usd_exact': usd_exact(d_a), 'first_notional_b_usd_exact': usd_exact(d_b),
                    'book_cap_pass_a': str(book_a).upper(), 'book_cap_pass_b': str(book_b).upper(),
                    'personal_cap_pass_a': str(personal_a).upper(), 'personal_cap_pass_b': str(personal_b).upper(),
                    'r37_book_min_a_usd_exact': usd_exact(checks[(a['model'], 'BOOK')][2]['min_cents']),
                    'r37_book_min_b_usd_exact': usd_exact(checks[(b['model'], 'BOOK')][2]['min_cents']),
                    'r37_book_guarantee_a_usd_exact': usd_exact(checks[(a['model'], 'BOOK')][2]['guarantee_cents']),
                    'r37_book_guarantee_b_usd_exact': usd_exact(checks[(b['model'], 'BOOK')][2]['guarantee_cents']),
                    'r37_personal_min_a_usd_exact': usd_exact(checks[(a['model'], 'PERSONAL')][2]['min_cents']),
                    'r37_personal_min_b_usd_exact': usd_exact(checks[(b['model'], 'PERSONAL')][2]['min_cents']),
                    'r37_personal_guarantee_a_usd_exact': usd_exact(checks[(a['model'], 'PERSONAL')][2]['guarantee_cents']),
                    'r37_personal_guarantee_b_usd_exact': usd_exact(checks[(b['model'], 'PERSONAL')][2]['guarantee_cents'])})
    return contributions


COMPARISON_FIELDS = ('pair', 'scenario', 'mode', 'cap', 'status', 'reason', 'initial_order',
                     'initial_delta_usd', 'initial_delta_usd_exact', 'min_delta_usd', 'min_delta_usd_exact',
                     'max_delta_usd', 'max_delta_usd_exact', 'negative_possible', 'positive_possible',
                     'both_strict_signs_possible', 'reverse_initial_order_possible', 'zero_status',
                     'zero_proof_reason', 'zero_target_gain_difference_cents_exact', 'loss_cap_a_usd_exact',
                     'loss_cap_b_usd_exact', 'estimated_reachability_bits', 'reachability_bit_budget',
                     'execution', 'actual_depth', 'actual_price', 'slippage', 'authorization')
WITNESS_FIELDS = ('pair', 'scenario', 'mode', 'cap', 'witness', 'security_id', 'symbol', 'q_a', 'q_b',
                  'signal_cents', 'limit_cents', 'first_price_cents', 'common_depth_shares',
                  'independent_depth_a_shares', 'independent_depth_b_shares', 'first_price_qty_a', 'first_price_qty_b',
                  'loss_a_usd_exact', 'loss_b_usd_exact', 'delta_adjustment_usd_exact', 'delta_usd_exact',
                  'book_loss_a_usd_exact', 'book_loss_b_usd_exact', 'exit_mark_a_usd_exact', 'exit_mark_b_usd_exact',
                  'first_notional_a_usd_exact', 'first_notional_b_usd_exact', 'book_cap_pass_a', 'book_cap_pass_b',
                  'personal_cap_pass_a', 'personal_cap_pass_b', 'r37_book_min_a_usd_exact', 'r37_book_min_b_usd_exact',
                  'r37_book_guarantee_a_usd_exact', 'r37_book_guarantee_b_usd_exact', 'r37_personal_min_a_usd_exact',
                  'r37_personal_min_b_usd_exact', 'r37_personal_guarantee_a_usd_exact', 'r37_personal_guarantee_b_usd_exact')


def evaluate(books, references):
    comparisons, witnesses = [], []
    for (model_a, model_b), scenario, mode, cap in itertools.product(MODELS, SCENARIOS, MODES, (False, True)):
        a, b = loader.price_book(books[model_a], scenario), loader.price_book(books[model_b], scenario)
        result = pairwise.analyze(a, b, mode, cap)
        initial = result['initial_nav_delta_cents']
        row = {'pair': model_a + '-' + model_b, 'scenario': scenario, 'mode': mode, 'cap': str(cap).upper(),
               'status': result['status'], 'reason': fmt(result['reason']), 'initial_order': result['initial_order'],
               'initial_delta_usd': usd_rounded(initial), 'initial_delta_usd_exact': usd_exact(initial),
               'zero_status': result['zero_status'], 'execution': 'UNKNOWN', 'actual_depth': 'UNKNOWN',
               'actual_price': 'UNKNOWN', 'slippage': 'UNKNOWN', 'authorization': 'NOT_GRANTED',
               'estimated_reachability_bits': fmt(result.get('estimated_reachability_bits')),
               'reachability_bit_budget': fmt(result.get('reachability_bit_budget')),
               'loss_cap_a_usd_exact': usd_exact(result['loss_limit_a_cents']) if result['loss_limit_a_cents'] is not None else '',
               'loss_cap_b_usd_exact': usd_exact(result['loss_limit_b_cents']) if result['loss_limit_b_cents'] is not None else ''}
        row.update({name: '' for name in ('min_delta_usd', 'min_delta_usd_exact', 'max_delta_usd', 'max_delta_usd_exact',
                                           'negative_possible', 'positive_possible', 'both_strict_signs_possible',
                                           'reverse_initial_order_possible', 'zero_proof_reason', 'zero_target_gain_difference_cents_exact')})
        if result['status'] == 'OK':
            lo, hi = result['min_delta_cents'], result['max_delta_cents']
            if lo > hi or result['min_witness']['delta_cents'] != lo or result['max_witness']['delta_cents'] != hi:
                raise ValueError('invalid bound or attaining witness')
            reverse = lo < 0 if initial > 0 else hi > 0 if initial < 0 else None
            row.update({'min_delta_usd': usd_rounded(lo), 'min_delta_usd_exact': usd_exact(lo),
                        'max_delta_usd': usd_rounded(hi), 'max_delta_usd_exact': usd_exact(hi),
                        'negative_possible': str(lo < 0).upper(), 'positive_possible': str(hi > 0).upper(),
                        'both_strict_signs_possible': str(lo < 0 < hi).upper(),
                        'reverse_initial_order_possible': str(reverse).upper() if reverse is not None else 'INITIAL_TIE',
                        'zero_proof_reason': result['zero_proof']['reason'],
                        'zero_target_gain_difference_cents_exact': str(result['zero_proof']['target_gain_difference_cents'])})
            if result['strict_sign_change'] != (lo < 0 < hi):
                raise ValueError('strict sign result differs')
            cases = [('MIN', result['min_witness']), ('MAX', result['max_witness'])]
            if result['zero_status'] == 'ATTAINABLE':
                if result['zero_witness'] is None or result['zero_witness']['delta_cents'] != 0:
                    raise ValueError('zero lacks an attaining witness')
                cases.append(('ZERO', result['zero_witness']))
            elif result['zero_status'] != 'NOT_ATTAINABLE' or result['zero_witness'] is not None or lo == 0 or hi == 0:
                raise ValueError('zero result contradicts a bound')
            for kind, witness in cases:
                witnesses.extend(witness_rows(a, b, mode, cap, witness, kind, scenario, references))
        elif result['status'] not in ('NO_FEASIBLE', 'UNKNOWN'):
            raise ValueError('unrecognized status')
        comparisons.append(row)
    return comparisons, witnesses


def main(root, output):
    output = Path(output)
    output.mkdir()
    try:
        books, refs, _, _, hashes = loader.read_inputs(root)
        comparisons, witnesses = evaluate(books, refs)
    except (loader.Stop, ValueError) as error:
        info = {'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {}),
                'action': getattr(error, 'action', 'inspect_calculation'), 'actual_depth': 'UNKNOWN',
                'actual_execution': 'UNKNOWN', 'FE': 'STOP', 'authorization': 'NOT_GRANTED',
                'new_trades': 'NOT_RUN', 'annual_path': 'NOT_RUN'}
        (output / 'status.json').write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        return 2
    write_csv(output / 'comparisons.csv', comparisons, COMPARISON_FIELDS)
    write_csv(output / 'witnesses.csv', witnesses, WITNESS_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': digest} for path, digest in sorted(hashes.items())], ('path', 'sha256'))
    code_dir = Path(__file__).resolve().parent
    code_paths = ('loader.py', 'pairwise.py', 'run.py', 'test_loader.py', 'test_pairwise.py', 'test_run.py')
    code_hashes = [{'path': 'research/hq_reviews/r38/results/terra_a/' + name,
                    'sha256': hashlib.sha256((code_dir / name).read_bytes()).hexdigest()} for name in code_paths]
    write_csv(output / 'code_hashes.csv', code_hashes, ('path', 'sha256'))
    summary = {'status': 'OK' if all(row['status'] == 'OK' for row in comparisons) else 'PARTIAL',
               'base_commit': '3e5ac754a588a6dd84d378be79d488fc7c577497',
               'protocol_commit': '606dad038672bdb34b4993d597d2514ab3c664d3',
               'resource_budget_commit': '9b7dae3335558def156e03f13aff223dd01e5f47', 'comparison_rows': len(comparisons), 'witness_security_rows': len(witnesses),
               'comparison_status_counts': {status: sum(row['status'] == status for row in comparisons)
                                            for status in ('OK', 'NO_FEASIBLE', 'UNKNOWN')},
               'loss_cap_basis': 'SUM_EXIT_SHARES_TIMES_SIGNAL_MARK', 'loss_cap_bps': 10, 'exit_fee_bps': 3,
               'r37_reference_rows_checked': len(refs), 'actual_depth': 'UNKNOWN', 'actual_first_price': 'UNKNOWN',
               'actual_execution': 'UNKNOWN', 'slippage': 'UNKNOWN', 'FE': 'STOP',
               'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT',
               'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN'}
    (output / 'status.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
