#!/usr/bin/env python3
"""Изолированная повторная проверка одной сессии Terra B по входам R30"""

import base64
import csv
import hashlib
import importlib.util
import io
import json
import sys
import types
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

HERE = 'research/hq_reviews/r30/results/terra_b'
R25 = 'research/hq_reviews/r25'
R26 = 'research/hq_reviews/r26'
R27 = 'research/hq_reviews/r27'
R29 = 'research/hq_reviews/r29'
R30 = 'research/hq_reviews/r30'
HANDOFF_SHA = 'f1e57357f978a690301b17e930c627850f42e6bcb6ec2d59f38f263276807a2a'
EVENT_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')
TERM_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'planned', 'per_share')
RIGHT_FIELDS = ('model', 'security_id', 'origin', 'scheduled_date', 'amount_usd')
VRSK, MRK, T, PFE = 'CUSIP.92345Y106', 'CUSIP.58933Y105', 'CUSIP.00206R102', 'CUSIP.717081103'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def table(payload):
    with io.StringIO(payload.decode('utf-8'), newline='') as stream:
        return list(csv.DictReader(stream))


def write(out, name, rows, fields):
    with (out / name).open('w', encoding='utf-8', newline='') as stream:
        w = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def canonical(rows, fields):
    return Counter(tuple(Decimal(str(r[k])) if k in ('amount_usd', 'per_share') else str(r[k]) for k in fields)
                   for r in rows)


class Inputs:
    def __init__(self, root):
        self.root, self.used, self.pins = Path(root).resolve(), {}, {}
        manifest = f'{R30}/inputs/handoff.sha256'
        self.pins[manifest] = HANDOFF_SHA
        for line in self.read(manifest).decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            self.pins[path] = digest
        for row in table(self.read(f'{R30}/inputs/kit.csv')):
            path, digest = row['path'], row['sha256']
            require(path not in self.pins or self.pins[path] == digest, 'conflicting_input_hash:' + path)
            self.pins[path] = digest

    def read(self, path):
        require(path in self.pins and not Path(path).is_absolute() and '..' not in Path(path).parts,
                'unlisted_input:' + path)
        payload = (self.root / path).read_bytes()
        require(sha(payload) == self.pins[path], 'input_hash_mismatch:' + path)
        self.used[path] = self.pins[path]
        return payload

    def csv(self, path):
        return table(self.read(path))

    def module(self, path):
        module = types.ModuleType('r30_checked_' + Path(path).stem)
        module.__file__ = str(self.root / path)
        exec(compile(self.read(path), path, 'exec'), module.__dict__)
        return module


def load_session(root):
    path = root / HERE / 'session.py'
    spec = importlib.util.spec_from_file_location('r30_terra_b_session', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def anchor(slot, previous, queue, positions):
    # Искусственная книга только для теста привязки, не снимок или выписка Sol 2
    doc = dict(kind='TEST_ONLY_SYNTHETIC_ACCOUNT_NOT_SOL2', path=slot['path'], model=slot['model'],
               asof=previous, queue_sha256=sha(queue), positions=positions,
               settled_usd='0', unsettled_usd='0', pending_trades=[], other_rights=[])
    return sha(encode(doc))


def document(slot, date, previous, queue, position, phase):
    positions = json.loads(position)['positions']
    value = dict(slot=slot, date=date, previous_date=previous,
                 account_sha256=anchor(slot, previous, queue, positions), queue_sha256=sha(queue),
                 positions_sha256=sha(position), phase_sha256=sha(phase))
    raw = encode(value)
    return raw, sha(raw)


def short_archive(inp, context, session):
    c, w, f = context.bundle.catalog, context.window, context.bundle.fixtures
    helper = context.bundle.archive_helpers()
    known_event_positions, init_ref, prefix_ref = helper.initial_archive(c)
    fills = helper.read(c, f'{R25}/pilot/nominal/prefix/fills.csv')
    checks = helper.read(c, f'{R26}/results/terra_a/output/full_checks.csv')
    require(len(checks) == 64 and all(r['match'] == 'PASS' for r in checks), 'full_phase_proof_incomplete')
    full_ref = f"R26_FULL_PHASE:{c.used[f'{R26}/results/terra_a/output/full_checks.csv']}"
    require(not helper.read(c, 'research/hq_reviews/r21/market/2020-01-31/events.csv'), 'unexpected_feb_source')
    control = inp.csv(f'{R30}/inputs/short.csv')
    short = {(r['model'], r['signal']): r for r in control if r['path'] == 'nominal'}
    require(len(short) == 6, 'short_control_count')
    slots = {(s['model'], s['signal']): dict(s) for s in context.slots if s['path'] == 'nominal'}
    lines, events, terms, snapshots, status = [], defaultdict(list), defaultdict(list), {}, []
    # Каждая сессия использует очередь предыдущего шага и полную опись до торгов
    for model in ('H', 'B', 'M'):
        cp, _ = f.fresh(c, model, '2019-12-31', 'ARCHIVE', init_ref)
        for signal, final in (('2019-12-31', '2020-01-31'), ('2020-01-31', '2020-02-03')):
            slot = slots[(model, signal)]
            days = [d for d in c.sessions[signal] if d <= final]
            require(len(days) == (21 if signal == '2019-12-31' else 1), 'unexpected_short_sessions')
            window_events, previous = [], signal
            for date in days:
                before = cp
                ids = set(c.universe['2019-12-31']) | set(c.universe[signal])
                quantities = {sid: sum(int(r['archived_fill']) for r in fills
                                       if r['model'] == model and r['security_id'] == sid and r['execution'] < date)
                              for sid in ids}
                require(all(q >= 0 for q in quantities.values()), 'negative_archive_position')
                if signal == '2019-12-31' and date in known_event_positions[model]:
                    for sid, q in known_event_positions[model][date].items():
                        require(quantities[sid] == q, 'archive_position_mismatch')
                pos, _ = f.positions(model, 'ARCHIVE', {date: quantities},
                                     evidence_ref='R25_PREFIX_INITIAL_HOLDINGS_AND_SAVED_FILLS')(date)
                phase, _ = f.phase(model, 'ARCHIVE', prefix_ref if signal == '2019-12-31' else full_ref)(date)
                raw, pin = document(slot, date, previous, before, pos, phase)
                output = session.step(inp.root, slot, raw, pin, before, pos, phase)
                result = output['result']
                require(result['status'] == 'CONDITIONAL' and result['checkpoint'] is not None
                        and result['last_closed_date'] == date and result['actual_cash_available'] == 'UNKNOWN',
                        'short_transition_stopped:' + model + ':' + date)
                cp = result['checkpoint']
                emitted, produced = result['events'], result['event_terms']
                require(len(emitted) == len(produced), 'event_term_count')
                events[model] += emitted
                terms[model] += produced
                window_events += emitted
                restored = w.restore_checkpoint(c, model, cp, sha(cp))
                rights = c.ledger.open_rights(restored['ledger_state'], c.calendar)
                lines.append(dict(case='archive_short', scope='ARCHIVE_MODEL_FIXTURE_ACCOUNT', path=slot['path'],
                                  model=model, signal=signal, date=date, previous_date=previous,
                                  queue_before_sha256=sha(before), queue_after_sha256=sha(cp),
                                  input_account='SYNTHETIC_TEST_ANCHOR_NOT_SOL2', positions_sha256=sha(pos),
                                  phase_sha256=sha(phase), status=result['status'], last_closed_date=date,
                                  events=len(emitted), event_keys='|'.join(
                                      ':'.join(str(e[k]) for k in ('security_id', 'type', 'origin')) for e in emitted),
                                  event_amounts_usd='|'.join(str(e['amount_usd']) for e in emitted),
                                  event_planned='|'.join(str(e['planned']) for e in produced),
                                  open_rights=len(rights), actual_cash='UNKNOWN', reason=''))
                previous = date
            reference = short[(model, signal)]
            require(len(window_events) == int(reference['events']) and len(rights) == int(reference['rights']),
                    'short_event_or_right_count')
            snapshots[(model, 'prefix' if signal == '2019-12-31' else 'full')] = cp
            status.append(dict(scope='prefix' if signal == '2019-12-31' else 'full', model=model,
                               sessions=len(days), events=len(window_events), open_rights=len(rights), status='PASS'))
    comparison = []
    for scope in ('prefix', 'full'):
        all_events, all_terms, rights = [], [], []
        for model in ('H', 'B', 'M'):
            all_events += [e for e in events[model] if scope == 'full' or e['date'] <= '2020-01-31']
            all_terms += [e for e in terms[model] if scope == 'full' or e['date'] <= '2020-01-31']
            cp = snapshots[(model, scope)]
            doc = w.restore_checkpoint(c, model, cp, sha(cp))
            rights += c.ledger.open_rights(doc['ledger_state'], c.calendar)
        for kind, actual, fields in (('events', all_events, EVENT_FIELDS), ('open_rights', rights, RIGHT_FIELDS),
                                     ('event_terms', all_terms, TERM_FIELDS)):
            saved = context.bundle.csv(f'{R27}/results/terra_b/output/archive_{scope}_{kind}.csv')
            require(canonical(actual, fields) == canonical(saved, fields), 'r27_control_mismatch:' + scope + ':' + kind)
            comparison.append(dict(scope=scope, kind=kind, source='R27', actual=len(actual), status='PASS'))
            if kind != 'event_terms':
                saved = helper.read(c, f'{R25}/pilot/nominal/{scope}/{kind}.csv')
                require(canonical(actual, fields) == canonical(saved, fields), 'r25_control_mismatch:' + scope + ':' + kind)
                comparison.append(dict(scope=scope, kind=kind, source='R25', actual=len(actual), status='PASS'))
    require([len([e for x in events.values() for e in x if e['date'] <= '2020-01-31']),
             sum(map(len, events.values()))] == [21, 24], 'event_count_not_21_and_24')
    return lines, [e for m in ('H', 'B', 'M') for e in events[m]], [e for m in ('H', 'B', 'M') for e in terms[m]], status, comparison


def fixture_input(inp, fixture, signal, date, quantities=None, rule_kind='KNOWN_RULE'):
    example = fixture.case(inp.root, signal, date, quantities=quantities, rule_kind=rule_kind)
    packet = json.loads(example['evidence'])
    queue = base64.b64decode(packet['checkpoint_b64'], validate=True)
    pos = base64.b64decode(packet['position_b64'], validate=True)
    phase = base64.b64decode(packet['phase_b64'], validate=True)
    previous = json.loads(queue)['asof']
    raw, pin = document(example['slot'], date, previous, queue, pos, phase)
    return example, queue, pos, phase, raw, pin


def invoke(session, inp, example, queue, pos, phase, raw, pin, synthetic, proof=None, proof_sha=None):
    try:
        answer = session.step(inp.root, example['slot'], raw, pin, queue, pos, phase,
                              synthetic=synthetic, proof=proof, proof_sha256=proof_sha)
        result = answer['result']
        return result['status'], result, ''
    except session.SessionStop as error:
        return 'STOP', None, str(error)


def short_line(case, example, queue, pos, phase, result, error, date):
    cp = result.get('checkpoint') if result else None
    emitted = result.get('events', []) if result else []
    terms = result.get('event_terms', []) if result else []
    quantities = json.loads(pos)['positions']
    blocking = result.get('stop', {}).get('blocking_keys', []) if result else []
    return dict(case=case, scope='ISOLATED_SYNTHETIC', path=example['slot']['path'], model=example['slot']['model'],
                signal=example['slot']['signal'], date=date, previous_date=json.loads(queue)['asof'],
                queue_before_sha256=sha(queue), queue_after_sha256=sha(cp) if cp else '',
                input_account='SYNTHETIC_TEST_ANCHOR_NOT_SOL2', positions_sha256=sha(pos), phase_sha256=sha(phase),
                status=result['status'] if result else 'STOP', last_closed_date=result['last_closed_date'] if result else json.loads(queue)['asof'],
                events=len(emitted), event_keys='|'.join(':'.join(str(e[k]) for k in ('security_id','type','origin')) for e in emitted),
                event_amounts_usd='|'.join(str(e['amount_usd']) for e in emitted),
                event_planned='|'.join(str(e['planned']) for e in terms),
                vrsk_shares=quantities.get(VRSK, {}).get('quantity', ''),
                mrk_shares=quantities.get(MRK, {}).get('quantity', ''),
                blocking_keys='|'.join(':'.join(str(k[n]) for n in ('security_id','event_type','origin')) for k in blocking),
                open_rights='', actual_cash='UNKNOWN', reason=(result.get('stop', {}).get('reason', '') if result else error))


def carry_fact(carry, row, possible):
    signal, date, sid = row['signal'], row['date'], row['security_id']
    earlier = sorted((x for x in carry if x['security_id'] == sid and x['signal'] <= signal),
                     key=lambda x: x['signal'])
    require(earlier and earlier[-1]['signal'] == signal, 'missing_carry_state')
    previous, latest_exit = '0', None
    for x in earlier:
        require(x['possible_before'] == previous, 'carry_not_contiguous')
        require(x['first_close_date'] < date, 'carry_uses_future_session')
        rule = x['rule']
        if rule == 'ACTIVE':
            require(x['active'] == '1' and x['possible_after'] == '1', 'invalid_active_rule')
        elif rule == 'NO_POSITION':
            require(x['active'] == '0' and previous == x['possible_after'] == '0', 'invalid_no_position_rule')
        elif rule in ('FULL_EXIT', 'LIMIT_MISS'):
            require(x['active'] == '0' and previous == '1' and x['first_close'] and x['sale_limit_cents'],
                    'invalid_limit_transition')
            meets = Decimal(x['first_close']) * 100 >= Decimal(x['sale_limit_cents'])
            require((rule == 'FULL_EXIT' and meets and x['possible_after'] == '0') or
                    (rule == 'LIMIT_MISS' and not meets and x['possible_after'] == '1'),
                    'invalid_limit_price')
            if rule == 'FULL_EXIT':
                latest_exit = x
        else:
            raise ValueError('unknown_carry_rule:' + rule)
        previous = x['possible_after']
    require(previous == possible, 'possible_stock_and_carry_differ')
    if previous == '1':
        fact = 'модель допускает позицию; фактическое положительное количество не доказано'
    else:
        fact = 'модельный ноль при полном исполнении и отсутствии иных поступлений; реальный остаток не доказан'
        if latest_exit:
            fact += (f"; выход зависит от уже наблюденной цены {latest_exit['first_close_date']} "
                     f"{latest_exit['first_close']} и порога {latest_exit['sale_limit_cents']} центов")
    return earlier[-1], fact


def june_comparison(expected, label, queue, pos, status, result):
    reference = expected[label]
    positions = json.loads(pos)['positions']
    vrsk = positions.get(VRSK, {}).get('quantity', 0)
    mrk = positions.get(MRK, {}).get('quantity', 0)
    previous = json.loads(queue)['asof']
    snapshot = result.get('checkpoint') if result else None
    through = result['last_closed_date'] if result else previous
    full = json.loads(snapshot if snapshot else queue)
    rights = sum((Decimal(r['amount_usd']) for r in full['ledger_state']['rights'] if r['status'] == 'OPEN'), Decimal(0))
    applied = sum(r['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL' for r in result['conditions']) if result else 0
    require((str(vrsk), str(mrk), status, through, str(int(bool(snapshot))), str(applied)) ==
            (reference['vrsk_shares'], reference['mrk_shares'], reference['status'], reference['through'],
             reference['snapshot'], reference['applied']), 'june_control_mismatch:' + label)
    require(rights == Decimal(reference['rights_at_last_close']), 'june_right_amount_mismatch:' + label)
    return dict(case=label, status=status, through=through, vrsk_shares=vrsk, mrk_shares=mrk,
                rights_usd=str(rights), snapshot=int(bool(snapshot)), applied=applied, match='PASS',
                reason_comparison='NOT_COMPARED_SOL2_AND_TERRAB_REJECT_AT_DIFFERENT_STAGES')


def blocked(inp, context, fixture, session):
    controls = inp.csv(f'{R30}/inputs/decisions.csv')
    gaps = inp.csv(f'{R30}/inputs/gaps.csv')
    require(len(gaps) == 43, 'wrong_gap_inventory')
    dependencies = context.csv(f'{R29}/inputs/dependencies.csv')
    selected = {(r['signal'], r['date'], r['security_id']): r for r in dependencies if r['event'] == 'STOP'}
    carry = inp.csv(f'{R26}/inputs/carry.csv')
    carry_by_key = {(r['signal'], r['security_id']): r for r in carry}
    require(len(carry_by_key) == len(carry), 'duplicate_carry_key')
    exit_row = carry_by_key[('2020-06-30', PFE)]
    later_row = carry_by_key[('2020-10-30', PFE)]
    require(exit_row['first_close_date'] == '2020-07-01' and exit_row['rule'] == 'FULL_EXIT'
            and exit_row['possible_after'] == '0'
            and Decimal(exit_row['first_close']) * 100 >= Decimal(exit_row['sale_limit_cents'])
            and later_row['rule'] == 'NO_POSITION' and later_row['possible_before'] == '0',
            'pfe_model_exit_not_supported')
    require(all(carry_by_key[key]['active'] == '1' and carry_by_key[key]['possible_after'] == '1'
                for key in (('2020-05-29', MRK), ('2020-09-30', T), ('2020-11-30', MRK))),
            'candidate_possible_stock_not_supported')
    # Список исходных ключей сохраняет 14 STOP и не считается разрешением
    groups = defaultdict(list)
    for r in controls:
        require(r['source_status'] == 'STOP', 'source_status_changed')
        groups[(r['signal'], r['date'])].append(r)
    require(len(controls) == 14 and len(groups) == 13 and len(selected) == 14
            and {(r['signal'], r['date'], r['security_id']) for r in controls} == set(selected),
            'wrong_source_stop_inventory')
    june_rows = inp.csv(f'{R30}/inputs/june.csv')
    june = {r['case']: r for r in june_rows}
    require(len(june_rows) == len(june) == 5 and set(june) ==
            {'matched', 'baseline', 'wrong_bytes', 'held_mrk', 'other_quantity'}, 'june_control_inventory')
    rows, lines, june_checks, june_input = [], [], [], None
    c = context.bundle.catalog
    for (signal, date), originals in sorted(groups.items()):
        ordinary = {VRSK: 3} if date == '2020-06-12' else {}
        ex, queue, pos, phase, day, day_pin = fixture_input(inp, fixture, signal, date, {date: ordinary})
        require(all(r['before'] == ex['before'] and r['evidence_sha256'] == ex['evidence_sha256'] for r in originals),
                'synthetic_input_not_equal_to_pinned_r30_decision')
        status, baseline, error = invoke(session, inp, ex, queue, pos, phase, day, day_pin, False)
        require(status == 'STOP' and baseline is not None and baseline['checkpoint'] is None
                and baseline['last_closed_date'] == json.loads(queue)['asof'] and not baseline['events'], 'baseline_not_stopped')
        condition_map = {(r['security_id'], r['event_type'], r['origin']): r for r in baseline['conditions']}
        require(len(condition_map) == len(originals), 'baseline_stop_count')
        zstatus, zero, zerror = invoke(session, inp, ex, queue, pos, phase, day, day_pin, True, ex['evidence'], ex['evidence_sha256'])
        pfe = any(r['security_id'] == PFE for r in originals)
        require((zstatus == 'STOP' and (zero is None or zero['checkpoint'] is None)) if pfe else
                (zstatus == 'CONDITIONAL' and zero is not None and zero['checkpoint']), 'synthetic_zero_unexpected_status')
        if pfe:
            old = [r for r in json.loads(queue)['ledger_state']['rights'] if r['security_id'] == PFE]
            require(len(old) == 1 and old[0]['status'] == 'OPEN' and old[0]['amount_usd'] == '0'
                    and old[0]['origin'] == '2020-11-05' and old[0]['scheduled_date'] == '2020-12-01'
                    and old[0]['actual_credit'] == old[0]['cash_available'] == 'UNKNOWN', 'pfe_open_right_lost')
        if date == '2020-06-12':
            event = [x for x in zero['events'] if x['security_id'] == VRSK]
            term = [x for x in zero['event_terms'] if x['security_id'] == VRSK]
            require(len(event) == len(term) == 1 and event[0]['amount_usd'] == '0.81'
                    and term[0]['planned'] == '2020-06-30', 'vrsk_june_wrong_amount_or_due')
            june_input = ex, queue, pos, phase, day, day_pin, baseline, zero
            lines.append(short_line('june_matched', ex, queue, pos, phase, zero, zerror, date))
            lines.append(short_line('june_baseline', ex, queue, pos, phase, baseline, error, date))
            june_checks.append(june_comparison(june, 'matched', queue, pos, zstatus, zero))
            june_checks.append(june_comparison(june, 'baseline', queue, pos, status, baseline))
        for original in originals:
            sid, kind, origin = original['security_id'], original['type'], original['origin']
            row = condition_map[(sid, kind, origin)]
            require(row['source_status'] == 'STOP' and row['action'] == 'STOP', 'source_stop_lost')
            term = next((t for t in c.terms if (t['signal'], t['date'], t['security_id']) == (signal, date, sid)), None)
            gap = selected.get((signal, date, sid), {})
            possible = gap.get('possible_stock', '')
            carry_row, fact = carry_fact(carry, original, possible)
            required = ('подтвердить природу и базу, связанные выпуски, состав и все старые права, включая неденежные'
                        if sid == PFE else 'полный состав до торгов, допущенные дата права, ставка, единица и отдельный допуск')
            if sid == T and date == '2020-10-08':
                required = 'подтвердить дату права США и полный состав до торгов на 08 и 09.10; при положительном количестве допустить условия'
                fact += '; ноль на 09.10 выводится только из заранее закрепленного полного искусственного правила неизменности'
            if sid == PFE:
                fact += '; старые права остаются'
            related = [r for r in c.events if (r['signal'], r['date'], r['security_id'], r['event_type']) ==
                       ('2020-10-30', '2020-11-05', PFE, 'dividends')] if sid == PFE else []
            if sid == PFE:
                require(len(related) == 1 and related[0]['scheduled_date'] == '2020-12-01'
                        and related[0]['cash_per_share_usd'] == '0.38', 'pfe_related_cash_mismatch')
            rows.append(dict(model=original['model'], signal=signal, date=date, security_id=sid, type=kind, origin=origin,
                             source_status='STOP', baseline='STOP', baseline_reason=row.get('reason', ''),
                             synthetic_zero_status=zstatus, synthetic_zero_scope='ISOLATED_SYNTHETIC',
                             possible_stock=possible, carry_rule=carry_row['rule'],
                             carry_first_close_date=carry_row['first_close_date'],
                             carry_possible_before=carry_row['possible_before'], carry_possible_after=carry_row['possible_after'],
                             candidate_per_share=term['amount_usd'] if term else '',
                             candidate_date=term['candidate_date'] if term else '', alternative_date=term['alternative_date'] if term else '',
                             planned_date=term['scheduled_date'] if term else '',
                             related_cash_per_share=related[0]['cash_per_share_usd'] if related else '',
                             related_cash_planned=related[0]['scheduled_date'] if related else '', required=required,
                             quantity_fact_without_future=fact, cash_available='UNKNOWN'))
    require(june_input is not None, 'june_case_missing')
    ex, queue, pos, phase, day, day_pin, baseline, zero = june_input
    wrong_status, wrong, wrong_error = invoke(session, inp, ex, queue, pos, phase, day, day_pin, True,
                                              ex['evidence'] + b' ', ex['evidence_sha256'])
    require(wrong_status == 'STOP' and (wrong is None or not wrong['checkpoint']), 'modified_evidence_was_accepted')
    lines.append(short_line('june_wrong_evidence', ex, queue, pos, phase, wrong, wrong_error, '2020-06-12'))
    june_checks.append(june_comparison(june, 'wrong_bytes', queue, pos, wrong_status, wrong))
    held = fixture_input(inp, fixture, '2020-05-29', '2020-06-12', {'2020-06-12': {VRSK: 3, MRK: 1}})
    he, hq, hp, hf, hd, hh = held
    held_status, held_result, held_error = invoke(session, inp, he, hq, hp, hf, hd, hh, True,
                                                  he['evidence'], he['evidence_sha256'])
    require(held_status == 'STOP' and (held_result is None or not held_result['checkpoint']), 'held_mrk_was_skipped')
    lines.append(short_line('june_mrk_positive', he, hq, hp, hf, held_result, held_error, '2020-06-12'))
    june_checks.append(june_comparison(june, 'held_mrk', hq, hp, held_status, held_result))
    changed = json.loads(pos)
    changed['positions'][VRSK]['quantity'] = 7
    pos7 = encode(changed)
    day7, pin7 = document(ex['slot'], '2020-06-12', '2020-06-11', queue, pos7, phase)
    changed_status, changed_result, changed_error = invoke(session, inp, ex, queue, pos7, phase, day7, pin7, True,
                                                          ex['evidence'], ex['evidence_sha256'])
    require(changed_status == 'STOP' and (changed_result is None or not changed_result['checkpoint']), 'different_quantity_was_accepted')
    lines.append(short_line('june_old_proof_new_quantity', ex, queue, pos7, phase, changed_result, changed_error, '2020-06-12'))
    june_checks.append(june_comparison(june, 'other_quantity', queue, pos7, changed_status, changed_result))
    # Нельзя получить 09.10 из будущего наблюдения вместо заранее известного правила
    for kind in ('NONE', 'FUTURE_OBSERVATION'):
        other = fixture_input(inp, fixture, '2020-09-30', '2020-10-08', rule_kind=kind)
        te, tq, tp, tf, td, th = other
        rejected, tr, why = invoke(session, inp, te, tq, tp, tf, td, th, True, te['evidence'], te['evidence_sha256'])
        require(rejected == 'STOP' and (tr is None or tr['checkpoint'] is None), 't_future_evidence_was_accepted')
        lines.append(short_line('t_' + kind.lower(), te, tq, tp, tf, tr, why, '2020-10-08'))
    return rows, lines, june_checks


def main(root, output):
    inp = Inputs(root)
    cond = inp.module(f'{R29}/results/terra_b/conditions.py')
    # fixtures29 импортирует проверенный conditions.py; фиксируем оба файла до загрузки
    fixture = inp.module(f'{R29}/results/terra_b/fixtures29.py')
    context = cond.Context(inp.root)
    session = load_session(inp.root)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    lines, events, terms, status, checks = short_archive(inp, context, session)
    blockers, isolated, june_checks = blocked(inp, context, fixture, session)
    write(out, 'sessions.csv', lines + isolated,
          ('case','scope','path','model','signal','date','previous_date','queue_before_sha256','queue_after_sha256',
           'input_account','positions_sha256','phase_sha256','status','last_closed_date','events','event_keys',
           'event_amounts_usd','event_planned','vrsk_shares','mrk_shares','blocking_keys','open_rights','actual_cash','reason'))
    write(out, 'events.csv', events, EVENT_FIELDS)
    write(out, 'event_terms.csv', terms, TERM_FIELDS)
    write(out, 'archive_checks.csv', checks, ('scope','kind','source','actual','status'))
    write(out, 'archive_windows.csv', status, ('scope','model','sessions','events','open_rights','status'))
    write(out, 'june_checks.csv', june_checks,
          ('case','status','through','vrsk_shares','mrk_shares','rights_usd','snapshot','applied','match','reason_comparison'))
    write(out, 'blockers.csv', blockers,
          ('model','signal','date','security_id','type','origin','source_status','baseline','baseline_reason',
           'synthetic_zero_status','synthetic_zero_scope','possible_stock','carry_rule','carry_first_close_date',
           'carry_possible_before','carry_possible_after','candidate_per_share','candidate_date',
           'alternative_date','planned_date','related_cash_per_share','related_cash_planned','required',
           'quantity_fact_without_future','cash_available'))
    versions = {**inp.used, **context.input_versions()}
    write(out, 'input_versions.csv', [dict(path=p, sha256=v) for p,v in sorted(versions.items())], ('path','sha256'))
    files = sorted(p for p in out.iterdir() if p.is_file() and p.name != 'output.sha256')
    (out / 'output.sha256').write_text(''.join(f'{sha(p.read_bytes())}  {p.name}\n' for p in files), encoding='utf-8')
    print('PASS: 66 последовательных сессий, 21+3 события, 14 исходных STOP; фактические деньги UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(Path(sys.argv[1]), Path(sys.argv[2]))
