"""Сборка диагностики R31 без сделок, календарного пути и реальных счетов"""

import base64
import csv
import hashlib
import importlib.util
import json
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
R29 = 'research/hq_reviews/r29/results/terra_b'
R30_DECISIONS = 'research/hq_reviews/r30/inputs/decisions.csv'
VRSK = 'CUSIP.92345Y106'
T = 'CUSIP.00206R102'
PFE = 'CUSIP.717081103'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def pinned_fixture(ctx):
    path = f'{R29}/fixtures29.py'
    ctx.read(f'{R29}/conditions.py')
    source = ctx.read(path)
    fixture = types.ModuleType('r31_pinned_r29_fixtures')
    fixture.__file__ = str(ctx.root / path)
    exec(compile(source, path, 'exec'), fixture.__dict__)
    return fixture


def write(path, rows):
    require(rows and all(set(row) == set(rows[0]) for row in rows), 'empty_or_inconsistent_output:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def document(slot, date, queue, positions, phase):
    previous = json.loads(queue)['asof']
    # Искусственный якорь не является снимком реального счета Sol 2
    anchor = dict(kind='TEST_ONLY_ACCOUNT_ANCHOR_NOT_SOL2', path=slot['path'], model=slot['model'],
                  asof=previous, queue_sha256=sha(queue), positions_sha256=sha(positions), cash='UNKNOWN')
    raw = encode(dict(slot=slot, date=date, previous_date=previous, account_sha256=sha(encode(anchor)),
                      queue_sha256=sha(queue), positions_sha256=sha(positions), phase_sha256=sha(phase)))
    return raw, sha(raw)


def unpack(example):
    packet = json.loads(example['evidence'])
    return (base64.b64decode(packet['checkpoint_b64'], validate=True),
            base64.b64decode(packet['position_b64'], validate=True),
            base64.b64decode(packet['phase_b64'], validate=True))


def assert_no_snapshot(value):
    if isinstance(value, dict):
        for key, child in value.items():
            require(key not in ('checkpoint', 'checkpoint_sha256', 'snapshot', 'evidence',
                                'evidence_sha256', 'event_feed'), 'unexpected_continuation_artifact:' + key)
            assert_no_snapshot(child)
    elif isinstance(value, (list, tuple)):
        for item in value:
            assert_no_snapshot(item)


def one(rows, sid):
    found = [row for row in rows if row['security_id'] == sid]
    require(len(found) == 1, 'missing_or_duplicate_condition:' + sid)
    return found[0]


def analyze(policy, root, source, example, scenario, proof_pin, pin_origin, *, unknown=False):
    slot = example['slot']
    date, sid = source['date'], source['security_id']
    queue, positions, phase = unpack(example)
    if unknown:
        inventory = json.loads(positions)
        inventory['positions'][sid]['quantity'] = None
        positions = encode(inventory)
    day, day_pin = document(slot, date, queue, positions, phase)
    # Ожидаемые хеши зафиксированы здесь до получения ответов диагностики
    require(sha(example['evidence']) == proof_pin, 'test_proof_pin_mismatch')
    args = (root, slot, date, queue, positions, phase, day, day_pin)
    baseline = policy.classify(*args)
    test = policy.illustrate(*args, evidence=example['evidence'], evidence_sha256=proof_pin)
    assert_no_snapshot(baseline)
    assert_no_snapshot(test)
    require(baseline['mode'] == 'CLOSED' and baseline['authorization'] == 'NOT_GRANTED'
            and baseline['account_action'] == 'STOP' and test['mode'] == 'TEST_ONLY'
            and test['authorization'] == 'NOT_GRANTED' and test['account_action'] == 'STOP',
            'diagnostic_unexpected_authorization')
    row, check = one(baseline['conditions'], sid), one(test['test_results'], sid)
    require(row['source_status'] == check['source_status'] == 'STOP' and row['actual_cash'] == 'UNKNOWN'
            and check['actual_cash'] == 'UNKNOWN', 'source_stop_or_cash_status_changed')
    if unknown:
        require(baseline['input_status'] == 'STOP' and row['quantity'] == 'UNKNOWN'
                and row['dependency_status'] == 'UNKNOWN' and check['diagnostic_status'] == 'UNKNOWN',
                'unknown_quantity_was_interpreted')
    elif scenario in ('zero', 't_without_rule', 't_future_observation', 'pfe_positive_old_right'):
        require(baseline['input_status'] == 'VALID' and row['quantity'] == 0
                and row['dependency_status'] == 'STOP', 'zero_input_not_valid')
    elif scenario in ('pfe_missing_old_right', 'pfe_changed_old_rate'):
        require(baseline['input_status'] == 'STOP' and row['quantity'] == 0
                and row['dependency_status'] == 'STOP', 'pfe_old_right_not_stopped')
    else:
        require(baseline['input_status'] == 'VALID' and row['quantity'] == 1
                and row['dependency_status'] == 'STOP', 'positive_input_not_valid')
    if scenario == 'zero' and sid != PFE:
        require(check['diagnostic_status'] == 'NO_NEW_CASH_CONDITIONAL', 'synthetic_zero_not_classified')
    elif unknown:
        require(check['diagnostic_status'] == 'UNKNOWN', 'unknown_was_not_retained')
    else:
        require(check['diagnostic_status'] == 'STOP', 'nonzero_or_basis_or_missing_rule_was_accepted')
    old = row['old_open_rights']
    if scenario == 'pfe_positive_old_right':
        require(isinstance(old, list) and any(r['security_id'] == PFE and r['origin'] == '2020-11-05'
                and r['quantity_before'] == 2 and r['amount_usd'] == '0.76'
                and r['scheduled_date'] == '2020-12-01' for r in old), 'positive_old_right_lost')
    if scenario == 'pfe_missing_old_right':
        require(row['pfe_prior_right_check'] == 'MISSING_FROM_QUEUE'
                and baseline['reason'] == 'pfe_prior_right_missing_from_queue', 'missing_old_right_unreported')
    if scenario == 'pfe_changed_old_rate':
        require(row['pfe_prior_right_check'] == 'DIFFERS_FROM_PINNED_SOURCE'
                and baseline['reason'] == 'pfe_prior_right_terms_mismatch'
                and any(r['security_id'] == PFE and r['amount_usd'] == '0.74' for r in old),
                'changed_old_right_unreported')
    return dict(scenario=scenario, scope='TEST_ONLY', authorization='NOT_GRANTED', path=slot['path'],
                model=slot['model'], signal=source['signal'], date=date, security_id=sid,
                event_type=row['event_type'], origin=row['origin'], source_status=row['source_status'],
                account_action=baseline['account_action'], input_status=baseline['input_status'],
                input_scope=baseline['input_scope'],
                last_closed_date=baseline['last_closed_date'], quantity=row['quantity'],
                quantity_scope=row['quantity_scope'], quantity_proof_sha256=row['quantity_proof_sha256'],
                dependency_status=row['dependency_status'], diagnostic_status=check['diagnostic_status'],
                diagnostic_reason=check['reason'], diagnostic_assessment=check['assessment'],
                related_securities_status=row['related_securities_status'],
                old_rights_status=row['old_rights_status'], old_rights_scope=row['old_rights_scope'],
                pfe_prior_right_check=row['pfe_prior_right_check'], old_open_rights=encode(old).decode('utf-8'),
                closed_missing_data=encode(row['missing_data']).decode('utf-8'), queue_sha256=sha(queue),
                evidence_pin=proof_pin, evidence_pin_origin=pin_origin, actual_cash='UNKNOWN')


def cases(ctx, fixture, policy):
    source = ctx.csv(policy.EVENTS)
    controls = ctx.csv(R30_DECISIONS)
    keys = ('signal', 'date', 'security_id')
    ctrl = {tuple(row[name] for name in keys): row for row in controls}
    require(len(source) == len(ctrl) == len(controls) == 14, 'source_or_r30_control_count')
    require({tuple(row[name] for name in keys) for row in source} == set(ctrl), 'source_or_control_keys')
    zero_by_day, result, pinned = {}, [], []
    for row in sorted(source, key=lambda x: (x['date'], x['security_id'])):
        signal, date, sid = (row[name] for name in keys)
        domain = (signal, date)
        control = ctrl[(signal, date, sid)]
        if domain not in zero_by_day:
            amounts = {VRSK: 3} if date == '2020-06-12' else {}
            zero_by_day[domain] = fixture.case(ctx.root, signal, date, quantities={date: amounts})
        zero = zero_by_day[domain]
        expected = control['evidence_sha256']
        require(control['source_status'] == 'STOP' and control['scope'] == 'ISOLATED_SYNTHETIC'
                and control['model'] == 'H' and control['origin'] == date
                and control['type'] == ('splits' if sid == PFE else 'dividends')
                and control['action_status'] == ('STOP' if sid == PFE else 'CONDITIONAL')
                and zero['before'] == control['before'] and sha(zero['evidence']) == expected,
                'r30_separately_pinned_zero_mismatch')
        result.append(analyze(policy, ctx.root, row, zero, 'zero', expected, 'PINNED_R30_DECISIONS'))
        amount = {sid: 1}
        if date == '2020-06-12':
            amount[VRSK] = 3
        held = fixture.case(ctx.root, signal, date, quantities={date: amount})
        held_pin = sha(held['evidence'])
        result.append(analyze(policy, ctx.root, row, held, 'one', held_pin, 'SYNTHETIC_PIN_BEFORE_CALL'))
        result.append(analyze(policy, ctx.root, row, zero, 'unknown', expected, 'PINNED_R30_UNCHANGED', unknown=True))
        pinned.append(dict(signal=signal, date=date, security_id=sid, source_status='STOP',
                           queue_sha256=zero['before'], evidence_sha256=expected,
                           source='R30_DECISIONS', status='PASS'))
    t_source = next(row for row in source if row['date'] == '2020-10-08' and row['security_id'] == T)
    for kind, label in (('NONE', 't_without_rule'), ('FUTURE_OBSERVATION', 't_future_observation')):
        example = fixture.case(ctx.root, t_source['signal'], t_source['date'], rule_kind=kind)
        pin = sha(example['evidence'])
        result.append(analyze(policy, ctx.root, t_source, example, label, pin, 'SYNTHETIC_PIN_BEFORE_CALL'))
    pfe_source = next(row for row in source if row['date'] == '2020-11-17' and row['security_id'] == PFE)
    previous = fixture._context(ctx.root)
    bundle = previous.bundle
    old = bundle.fixtures.synthetic_right(bundle.catalog, pfe_source['signal'], '2020-11-05', '2020-11-16',
                                          PFE, '0.38', '2020-12-01', 2)
    example = fixture.case(ctx.root, pfe_source['signal'], pfe_source['date'], checkpoint=old['checkpoint'])
    pin = sha(example['evidence'])
    result.append(analyze(policy, ctx.root, pfe_source, example, 'pfe_positive_old_right', pin,
                          'SYNTHETIC_PIN_BEFORE_CALL'))
    empty, _ = bundle.fixtures.empty_before(bundle.catalog, 'H', pfe_source['signal'], pfe_source['date'])
    missing = fixture.case(ctx.root, pfe_source['signal'], pfe_source['date'], checkpoint=empty)
    result.append(analyze(policy, ctx.root, pfe_source, missing, 'pfe_missing_old_right',
                          sha(missing['evidence']), 'SYNTHETIC_PIN_BEFORE_CALL'))
    changed = bundle.fixtures.synthetic_right(bundle.catalog, pfe_source['signal'], '2020-11-05', '2020-11-16',
                                              PFE, '0.37', '2020-12-01', 2)
    mismatch = fixture.case(ctx.root, pfe_source['signal'], pfe_source['date'], checkpoint=changed['checkpoint'])
    result.append(analyze(policy, ctx.root, pfe_source, mismatch, 'pfe_changed_old_rate',
                          sha(mismatch['evidence']), 'SYNTHETIC_PIN_BEFORE_CALL'))
    require(len(result) == 47 and len(pinned) == 14, 'test_case_count')
    return result, pinned


def main(root, output):
    root = Path(root).resolve()
    policy = module('r31_terra_b_policy', HERE / 'policy.py')
    financial = module('r31_terra_b_financial', HERE / 'financial.py')
    ctx = policy.Context(root)
    # Те же закрепленные транзитивные входы загружают отдельные вызовы policy
    ctx.prior.bundle
    fixture = pinned_fixture(ctx)
    test_rows, pins = cases(ctx, fixture, policy)
    figures = financial.build(root)
    require(len(figures['dependencies']) == 14 and len(figures['t_cases']) == 6, 'financial_case_count')
    versions = dict(ctx.input_versions())
    for path, digest in figures['input_versions'].items():
        require(path not in versions or versions[path] == digest, 'input_version_conflict:' + path)
        versions[path] = digest
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'dependencies.csv', figures['dependencies'])
    write(out / 't_cases.csv', figures['t_cases'])
    write(out / 'test_only.csv', test_rows)
    write(out / 'fixed_pins.csv', pins)
    write(out / 'input_versions.csv', [dict(path=path, sha256=value) for path, value in sorted(versions.items())])
    files = sorted(path for path in out.iterdir() if path.is_file() and path.name != 'output.sha256')
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files), encoding='utf-8')
    print('PASS: 14 исходных STOP, 47 отдельных TEST_ONLY случаев, 6 сравнений T; фактические деньги UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
