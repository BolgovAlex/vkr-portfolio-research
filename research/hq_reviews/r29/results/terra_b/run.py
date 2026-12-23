"""Воспроизводимая проверка условий R29 на отдельных состояниях."""

import base64
import csv
import hashlib
import io
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import conditions
import barrier_probe
import example
import fixtures29


REVISION = 'f0e581bc16ef5397973c573795cfd979b8608d1e'
ROLE = 'research/hq_reviews/r29/results/terra_b'
SOURCE = 'research/hq_reviews/r29/inputs/conditions.csv'
PREFIX = 'research/hq_reviews/r27/results/terra_b/output/prefix_H_checkpoint.json'
PREFIX_SHA = '8ef17df99a447ea8037eb1feb8948297667cddbd62e301363b74f24a3d7b0f60'
ARCHIVE_EVENTS = 'research/hq_reviews/r28/results/terra_b/output/archive_full_events.csv'
DTE = 'CUSIP.233331107'
MRK = 'CUSIP.58933Y105'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'
VRSK = 'CUSIP.92345Y106'
KEY = ('model', 'signal', 'date', 'security_id', 'type', 'origin')
REQUIRED = ('path', *KEY, 'source_status', 'action', 'action_status', 'reason', 'scope',
            'queue_sha256', 'proof_sha256', 'evidence_sha256', 'result_sha256', 'actual_cash')
FIELDS = ('case', 'tested_security_id', *REQUIRED, 'planned_date', 'possible_dates',
          'candidate_amount_usd', 'unit', 'related_cash_planned_date', 'related_cash_per_share_usd')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def b64(payload):
    return base64.b64encode(payload).decode('ascii')


def one(items, reason):
    items = list(items)
    require(len(items) == 1, reason)
    return items[0]


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def csv_bytes(rows):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode('utf-8')


def inventory(ctx):
    """Сверить полный перечень 13 денежных флагов с отдельной исходной лентой."""
    source = ctx.csv(SOURCE)
    require(len(source) == 13 and all(r['model'] == 'H' and r['source_status'] == 'STOP' for r in source),
            'invalid_source_cash_inventory')
    source_keys = {(r['model'], r['signal'], r['date'], r['security_id'], r['event_type'], r['origin'])
                   for r in source}
    require(len(source_keys) == 13, 'duplicate_source_cash_key')
    bundle, window = ctx.bundle, ctx.window
    flagged = []
    for row in bundle.catalog.events:
        try:
            window.base_gate(row)
        except window.Stop:
            flagged.append(row)
    keys = {('H', r['signal'], r['date'], r['security_id'], r['event_type'], r['date']) for r in flagged}
    cash_keys = {key for key in keys if key[4] == 'dividends'}
    pfe_key = ('H', '2020-10-30', '2020-11-17', PFE, 'splits', '2020-11-17')
    require(len(flagged) == len(keys) == 14 and cash_keys == source_keys and keys - cash_keys == {pfe_key},
            'source_and_tape_disagree')
    grouped = defaultdict(list)
    for row in flagged:
        grouped[row['signal'], row['date']].append(row)
    require(len(grouped) == 13 and len({signal for signal, _ in grouped}) == 10,
            'unexpected_source_day_count')
    require({r['security_id'] for r in grouped['2020-05-29', '2020-06-12']} == {DTE, MRK},
            'simultaneous_1206_keys_missing')
    return grouped


def checked(args, expected_rows, root):
    rows = conditions.resolve(root, **args)
    expected = {('H', r['signal'], r['date'], r['security_id'], r['event_type'], r['date'])
                for r in expected_rows}
    actual = {tuple(row[field] for field in KEY) for row in rows}
    require(len(rows) == len(expected) and actual == expected, 'resolved_key_inventory_mismatch')
    for row in rows:
        require(all(isinstance(row.get(field), str) for field in REQUIRED), 'resolved_non_string_field')
        require(row['path'] == args['slot']['path'] and row['model'] == args['slot']['model']
                and row['signal'] == args['slot']['signal'] and row['queue_sha256'] == args['before']
                and row['evidence_sha256'] == args['evidence_sha256'], 'resolved_binding_mismatch')
        require(row['scope'] == 'SYNTHETIC' and row['source_status'] == 'STOP'
                and row['actual_cash'] == 'UNKNOWN' and row['reason'], 'resolved_source_status_mismatch')
        require(row['action_status'] in {'STOP', 'UNKNOWN', 'CONDITIONAL'}, 'invalid_action_status')
        if row['action_status'] == 'CONDITIONAL':
            require(row['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL' and len(row['proof_sha256']) == 64
                    and row['result_sha256'] == conditions.result_sha256(args['result']),
                    'invalid_conditional_binding')
    return rows


def record(report, label, tested, rows, source_rows, bundle):
    by_key = {(r['signal'], r['date'], r['security_id'], r['event_type']): r for r in source_rows}
    for row in rows:
        source = by_key[row['signal'], row['date'], row['security_id'], row['type']]
        plan = conditions._plan(bundle, source)
        plan['possible_dates'] = '|'.join(plan['possible_dates'])
        report.append(dict(case=label, tested_security_id=tested, **row, **plan))


def resolved_cases(root, ctx, groups):
    report, example_args, pfe_zero = [], None, None
    for (signal, day), sources in sorted(groups.items()):
        # Единственный ненулевой обычный выпуск нужен для проверки 12 июня
        ordinary = {VRSK: 3} if (signal, day) == ('2020-05-29', '2020-06-12') else {}
        zero = fixtures29.case(root, signal, day, quantities={day: ordinary})
        rows = checked(zero, sources, root)
        if any(s['security_id'] == PFE for s in sources):
            require(all(r['action'] == r['action_status'] == 'STOP' for r in rows), 'pfe_zero_must_stop')
            packet = json.loads(zero['evidence'])
            checkpoint = json.loads(base64.b64decode(packet['checkpoint_b64'], validate=True))
            right = one((r for r in checkpoint['ledger_state']['rights'] if r['security_id'] == PFE),
                        'missing_pfe_open_right')
            require((right['status'], right['amount_usd'], right['scheduled_date'], right['actual_credit'],
                     right['cash_available']) == ('OPEN', '0', '2020-12-01', 'UNKNOWN', 'UNKNOWN'),
                    'pfe_zero_right_mismatch')
            pfe_zero = {name: right[name] for name in ('status', 'origin', 'scheduled_date', 'amount_usd',
                                                       'actual_credit', 'cash_available')}
        else:
            require(all(r['action_status'] == 'CONDITIONAL' for r in rows), 'zero_case_not_conditional')
        record(report, 'ZERO', '', rows, sources, ctx.bundle)
        if day == '2020-06-12':
            example_args = zero
            event = one((e for e in zero['result']['events'] if e['security_id'] == VRSK), 'missing_vrsk_event')
            term = one((e for e in zero['result']['event_terms'] if e['security_id'] == VRSK), 'missing_vrsk_term')
            require((event['type'], event['amount_usd'], term['planned']) ==
                    ('dividend_entitlement', '0.81', '2020-06-30'), 'vrsk_event_mismatch')
        for source in sorted(sources, key=lambda x: (x['security_id'], x['event_type'])):
            sid = source['security_id']
            for label, quantity, omitted in (('POSITIVE', 1, set()), ('UNKNOWN', None, set()),
                                             ('MISSING_PROOF', 0, {sid})):
                quantities = {**ordinary, sid: quantity} if not omitted else ordinary
                args = fixtures29.case(root, signal, day, quantities={day: quantities}, omitted=omitted)
                rejected = checked(args, sources, root)
                require(args['result']['status'] == 'STOP' and args['result']['checkpoint'] is None
                        and not args['result']['events'] and not args['result']['event_terms'],
                        'day_stop_not_atomic')
                require(all(r['action_status'] == 'STOP' and r['action'] != 'SKIP_NEW_ACCRUAL_CONDITIONAL'
                            for r in rejected), 'negative_case_permitted')
                record(report, label, sid, rejected, sources, ctx.bundle)
    if example_args is None or pfe_zero is None:
        raise ValueError('required_examples_missing')
    return report, example_args, pfe_zero


def t_cases(root, groups):
    signal, day = '2020-09-30', '2020-10-08'
    comparisons = []
    for kind in ('KNOWN_RULE', 'NONE', 'FUTURE_OBSERVATION'):
        args = fixtures29.case(root, signal, day, rule_kind=kind)
        row = one(checked(args, groups[signal, day], root), 't_key_mismatch')
        expected = 'CONDITIONAL' if kind == 'KNOWN_RULE' else 'STOP'
        require(row['security_id'] == T and row['action_status'] == expected, 't_rule_result_mismatch')
        packet = json.loads(args['evidence'])
        rule = packet['future_rule']
        comparisons.append(dict(rule=kind, status=row['action_status'], reason=row['reason'],
                                known_at=None if rule is None else rule['known_at'],
                                possible_dates=packet['proofs'][0]['possible_dates'],
                                evidence_sha256=args['evidence_sha256']))
    return comparisons


def old_right_and_path(root, ctx, groups, example_args):
    signal, day = '2020-05-29', '2020-06-12'
    bundle = ctx.bundle
    previous = bundle.fixtures.synthetic_right(bundle.catalog, signal, '2020-06-02', '2020-06-11',
                                               DTE, '0.5', day, 1)
    right_before = one(json.loads(previous['checkpoint'])['ledger_state']['rights'], 'old_right_before_mismatch')
    args = fixtures29.case(root, signal, day, quantities={day: {VRSK: 3}}, checkpoint=previous['checkpoint'])
    rows = checked(args, groups[signal, day], root)
    require(all(r['action_status'] == 'CONDITIONAL' for r in rows), 'old_right_case_not_conditional')
    result = args['result']
    after = one((r for r in json.loads(result['checkpoint'])['ledger_state']['rights']
                 if (r['security_id'], r['origin']) == (DTE, '2020-06-02')), 'old_right_after_mismatch')
    for field in ('model', 'security_id', 'origin', 'per_share_usd', 'amount_usd', 'quantity_before',
                  'scheduled_date', 'source_signature', 'cash_available', 'actual_credit'):
        require(after[field] == right_before[field], 'old_right_changed_' + field)
    require((right_before['status'], after['status'], after['paid_date'], after['cash_available'],
             after['actual_credit']) == ('OPEN', 'PAID_CONDITIONAL', day, 'UNKNOWN', 'UNKNOWN'),
            'old_right_status_mismatch')
    payment = one((r for r in result['events'] if (r['security_id'], r['type'], r['origin']) ==
                   (DTE, 'dividend_payment', '2020-06-02')), 'old_payment_missing')
    require(payment['amount_usd'] == '0.5', 'old_payment_amount_mismatch')
    one((r for r in result['events'] if r['security_id'] == VRSK and r['amount_usd'] == '0.81'),
        'old_right_vrsk_missing')
    one((r for r in result['event_terms'] if (r['security_id'], r['origin'], r['planned']) ==
         (DTE, '2020-06-02', day)), 'old_right_terms_missing')

    zero_slot = one((s for s in ctx.slots if (s['path'], s['model'], s['signal']) == ('zero', 'H', signal)),
                    'zero_slot_missing')
    require(zero_slot['forecast_sha256'] == example_args['slot']['forecast_sha256'],
            'expected_common_forecast_changed')
    mixed = dict(example_args, slot=zero_slot)
    try:
        conditions.resolve(root, **mixed)
    except conditions.ConditionError as error:
        require(error.reason == 'evidence_slot_scope_or_schema_mismatch', 'unexpected_cross_path_error')
        cross = dict(supplied_slot_path='zero', evidence_path='nominal', outcome='REJECTED', reason=error.reason,
                     forecast_sha256=zero_slot['forecast_sha256'])
    else:
        raise ValueError('cross_path_not_rejected')
    old = dict(before_status=right_before['status'], after_status=after['status'],
               actual_credit=after['actual_credit'], cash_available=after['cash_available'],
               events=result['events'], event_terms=result['event_terms'],
               result_sha256=conditions.result_sha256(result), source_status='STOP')
    return old, cross


def archive_case(root, ctx):
    """Проверить переход одного сохраненного дня, не перезапуская архивное окно."""
    ctx._pin(PREFIX, PREFIX_SHA)
    checkpoint = ctx.read(PREFIX)
    expected = one((r for r in ctx.csv(ARCHIVE_EVENTS)
                    if (r['model'], r['date'], r['security_id'], r['type'], r['origin']) ==
                    ('H', '2020-02-03', 'CUSIP.92343V104', 'dividend_payment', '2020-01-09')),
                   'archive_reference_key_missing')
    bundle, producer = ctx.bundle, ctx.producer
    fixture, window, cat = bundle.fixtures, bundle.window, bundle.catalog
    slot = one((s for s in ctx.slots if (s['path'], s['model'], s['signal']) ==
                ('nominal', 'H', '2020-01-31')), 'archive_slot_missing')
    day = '2020-02-03'
    phase = fixture.phase('H', 'ARCHIVE')
    phase_payload, phase_sha = phase(day)
    positions = fixture.positions('H', 'ARCHIVE', {})
    result = producer.process_window(bundle, 'H', slot['signal'], day, checkpoint, PREFIX_SHA,
                                     positions, phase, position_pins={}, phase_pins={day: phase_sha},
                                     accept_fixed_tape=True)
    require(result['status'] == 'CONDITIONAL' and result['events'] == [expected]
            and expected['amount_usd'] == '78.72', 'archive_event_mismatch')
    packet = dict(format='R29_TERRA_B_EVIDENCE_V1', slot=slot, scope='ARCHIVE', mode='BASELINE',
                  session=day, queue_sha256=PREFIX_SHA, checkpoint_b64=b64(checkpoint),
                  calendar_sha256=cat.calendar.sha256, position_b64='', position_pins={},
                  phase_b64=b64(phase_payload), phase_sha256=phase_sha, proofs=[], future_rule=None)
    evidence = window.encode(packet)
    rows = conditions.resolve(root, slot, PREFIX_SHA, result, evidence, sha(evidence))
    require(rows == [], 'archive_unexpected_conditions')
    wrong = dict(result, events=[])
    try:
        conditions.resolve(root, slot, PREFIX_SHA, wrong, evidence, sha(evidence))
    except conditions.ConditionError as error:
        require(error.reason == 'r28_result_mismatch', 'archive_unexpected_tamper_error')
    else:
        raise ValueError('archive_modified_result_accepted')
    state = json.loads(result['checkpoint'])['ledger_state']['rights']
    right = one((r for r in state if (r['model'], r['security_id'], r['origin']) ==
                 ('H', 'CUSIP.92343V104', '2020-01-09')), 'archive_right_missing')
    require((right['status'], right['cash_available'], right['actual_credit']) ==
            ('PAID_CONDITIONAL', 'UNKNOWN', 'UNKNOWN'), 'archive_right_state_mismatch')
    return dict(scope='ARCHIVE', mode='BASELINE', phase='R27_FIXTURE', before_sha256=PREFIX_SHA,
                evidence_sha256=sha(evidence), result_sha256=conditions.result_sha256(result),
                source_conditions=rows, events=result['events'], event_terms=result['event_terms'],
                right_status=right['status'], actual_credit=right['actual_credit'],
                cash_available=right['cash_available'], modified_result='REJECTED')


def example_document(args):
    result = dict(args['result'])
    checkpoint = result.pop('checkpoint')
    result['checkpoint_b64'] = None if checkpoint is None else b64(checkpoint)
    return dict(slot=args['slot'], before=args['before'], result=result,
                evidence_b64=b64(args['evidence']), evidence_sha256=args['evidence_sha256'])


def main(argv):
    if len(argv) != 3:
        raise SystemExit('usage: run.py ROOT NEW_OUTPUT_DIRECTORY')
    root, output = Path(argv[1]).resolve(), Path(argv[2]).resolve()
    require((root / ROLE).resolve() == HERE, 'root_does_not_match_script')
    require(not output.exists() and output.parent.is_dir(), 'output_must_be_new_directory')
    ctx = conditions.Context(root)
    groups = inventory(ctx)
    report, args, pfe_zero = resolved_cases(root, ctx, groups)
    t = t_cases(root, groups)
    old, cross = old_right_and_path(root, ctx, groups, args)
    archive = archive_case(root, ctx)
    legacy_consumer = barrier_probe.probe(ctx, args, conditions.resolve(root, **args))
    versions = ctx.input_versions()
    for name in ('conditions.py', 'fixtures29.py', 'barrier_probe.py', 'example.py', 'run.py'):
        path = f'{ROLE}/{name}'
        versions[path] = sha((root / path).read_bytes())
    cases = dict(source_revision=REVISION, python=sys.version.split()[0], python_implementation=sys.implementation.name,
                 original_cash_keys=13, original_pfe_keys=1,
                 resolved_rows=len(report), result_status_counts=dict(sorted(Counter(r['action_status'] for r in report).items())),
                 t_rule=t, pfe_zero_open_right=pfe_zero, old_right=old, cross_path=cross, archive=archive,
                 r28_consumer=legacy_consumer,
                 limits=['Каждый SYNTHETIC случай - отдельное состояние, годовой путь не построен',
                         'Все 72 строки расписания имеют authorization NOT_GRANTED',
                         'Исходный STOP сохраняется, фактическое зачисление и доступность денег UNKNOWN',
                         'Для T правило заранее задано искусственно, реальные будущие наблюдения не используются',
                         'PFE остается STOP при нулевой денежной записи',
                         'Плановая дата 2021 года - только атрибут разрешенного источника'])
    payloads = {
        'resolved.csv': csv_bytes(report),
        'cases.json': json_bytes(cases),
        'example_2020-06-12.json': json_bytes(example_document(args)),
        'example_2020-06-12.evidence.sha256': (args['evidence_sha256'] + '\n').encode('ascii'),
        'input_versions.json': json_bytes(dict(sorted(versions.items()))),
    }
    payloads['output.sha256'] = ''.join(f'{sha(data)}  {name}\n' for name, data in sorted(payloads.items())).encode('ascii')
    output.mkdir()
    for name, payload in payloads.items():
        (output / name).write_bytes(payload)
    demonstration = example.demonstrate(root, output / 'example_2020-06-12.json',
                                        output / 'example_2020-06-12.evidence.sha256')
    require(demonstration['conditions'] and demonstration['authorization'] == 'NOT_GRANTED',
            'example_roundtrip_failed')
    print(json.dumps(dict(source_keys=14, resolved_rows=len(report), output_sha256=sha(payloads['output.sha256'])),
                     sort_keys=True))


def safe_main(argv):
    """Сохранить STOP при ошибке сборки, не затрагивая существующий каталог"""
    output = Path(argv[2]).resolve() if len(argv) == 3 else None
    new_output = output is not None and not output.exists() and output.parent.is_dir()
    try:
        main(argv)
    except Exception as error:
        if new_output:
            output.mkdir(exist_ok=True)
            reason = getattr(error, 'reason', str(error) or type(error).__name__)
            if not isinstance(reason, str) or '/' in reason or '\\' in reason:
                reason = type(error).__name__
            key = getattr(error, 'key', {})
            if not isinstance(key, dict):
                key = {}
            key = {name: value for name, value in key.items() if isinstance(value, str)
                   and not value.startswith('/') and '\\' not in value}
            failure = dict(status='STOP', source_revision=REVISION, reason=reason,
                           key=key, actual_cash_available='UNKNOWN', authorization='NOT_GRANTED')
            (output / 'STOP.json').write_bytes(json_bytes(failure))
            files = sorted(path for path in output.iterdir() if path.is_file() and path.name != 'output.sha256')
            (output / 'output.sha256').write_text(
                ''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files), encoding='ascii')
        print('STOP: ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == '__main__':
    safe_main(sys.argv)
