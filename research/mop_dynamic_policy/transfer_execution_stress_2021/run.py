"""Compare three dated execution-access schedules on the restored 2021 path."""

import argparse
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.mop_dynamic_policy.transfer_annual_2021 import run as baseline
from tools.stage_close.s03 import file_info


HERE = Path(__file__).resolve().parent
REFERENCE = baseline.HERE / 'result.json'
REFERENCE_SHA = 'a0e2f6ac320692500e91acac0381288da56dabf0d6a4e61ef64ac05c908af09c'
PROTOCOL_SHA = 'cb10063f837303bb7eeea644bc5bde3d0255f245717b19be2766e62eca2e8990'
MASKS = {
    'control': (),
    'consecutive': (date(2021, 6, 1), date(2021, 7, 1), date(2021, 8, 2)),
    'spaced': (date(2021, 3, 1), date(2021, 7, 1), date(2021, 11, 1)),
}


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def dated_fields(book, cutoff, schedule=None):
    def signal_in_scope(day):
        return day <= cutoff and (schedule is None or schedule[day] <= cutoff)

    return {
        'signals': {day: state for day, state in book['signals'].items() if signal_in_scope(day)},
        'submitted': [row for row in book['submitted'] if signal_in_scope(row[0])],
        'fills': [row for row in book['fills'] if row[0] <= cutoff],
        'daily': [row for row in book['daily'] if row['date'] <= cutoff],
    }


def verify_fields(expected, actual, example):
    for field in expected:
        if expected[field] != actual[field]:
            raise ValueError(f'{example}: расходится {field}')


def independently_replay_prefix(name, spec, study, tape, settings, book, schedule, cutoff):
    end = date.fromisoformat(cutoff)
    short_tape, short_settings = baseline.nominal.gate.through(tape, settings, end)
    marks, actions, signals, clocks, releases, cta, halts, trading, instruments, sources = short_tape
    short_tape = (marks.loc[:pd.Timestamp(end)], {day: actions[day] for day in actions if day <= end},
                  signals, clocks, releases, cta, {key for key in halts if key[0] <= end},
                  {key for key in trading if key[0] <= end}, instruments, sources)
    short = baseline.normalize(baseline.try_one(name, spec, study, short_tape, short_settings))
    short_fields = dated_fields(short, cutoff)
    if short['status'] != 'complete' or short_fields['daily'][-1]['date'] != cutoff:
        raise ValueError(f'{name}: короткий счет остановился до {cutoff}')
    verify_fields(dated_fields(book, cutoff, schedule), short_fields, (name, cutoff))
    return {'through': cutoff, 'evaluations': len(short_fields['daily']),
            'signals': len(short_fields['signals']), 'sha256': digest(short_fields)}


def metrics(fields):
    rows, fills = fields['daily'], fields['fills']
    navs = [Decimal(row['nav_usd']) for row in rows]
    notionals = [abs(Decimal(fill[2])) * Decimal(fill[3]) for fill in fills]
    with localcontext() as context:
        context.prec = 40
        mean_nav = sum(navs, Decimal(0)) / len(navs)
        return {
            'last_close': rows[-1]['date'], 'evaluations': len(rows), 'signals': len(fields['signals']),
            'nav_usd': navs[-1], 'log_growth': round((navs[-1] / navs[0]).ln(), 12),
            'maximum_drawdown': round(max(Decimal(row['drawdown']) for row in rows), 12),
            'commissions_usd': sum((Decimal(fill[-1]) for fill in fills), Decimal(0)),
            'submitted_lines': sum(len(orders) for _, _, orders in fields['submitted']),
            'filled_lines': len(fills),
            'traded_notional_over_mean_nav': round(sum(notionals, Decimal(0)) / mean_nav, 12),
        }


def access_receipt(book, schedule, closed, removed, halts):
    result = {day: {'submitted': 0, 'removed_access_rejections': 0,
                    'other_access_rejections': 0, 'filled': 0} for day in closed}
    for signal, _, orders in book['submitted']:
        execution = schedule[signal]
        if execution not in closed:
            continue
        row = result[execution]
        row['submitted'] += len(orders)
        if execution <= book['daily'][-1]['date']:
            for key, _, _ in orders:
                if (execution, key) in removed and (execution, key) not in halts:
                    row['removed_access_rejections'] += 1
                else:
                    row['other_access_rejections'] += 1
    for execution, *_ in book['fills']:
        if execution in closed:
            raise ValueError(f'Найдено исполнение на закрытой сессии {execution}')
    for day, row in result.items():
        row['session_reached'] = day <= book['daily'][-1]['date']
    return result


def run():
    reference, protocol = file_info(REFERENCE), file_info(HERE / 'PROTOCOL.md')
    if reference['sha256'] != REFERENCE_SHA or protocol['sha256'] != PROTOCOL_SHA:
        raise ValueError('Изменилась принятая квитанция или зафиксированный протокол')
    accepted = baseline.load_json(REFERENCE)['books']
    study = baseline.scenario_inputs()
    raw, _ = baseline.source_tape(baseline.FIRST, baseline.LAST, baseline.load_json(baseline.RULE))
    earlier, base_rights, _ = baseline.source_rights(raw)
    prepared, rights, _ = baseline.restore(earlier, base_rights, end=baseline.LAST)
    options = {**baseline.load_json(baseline.LEDGER_RULE), 'first_session': str(baseline.FIRST)}
    tape, settings = baseline.nominal.gate.through(prepared, options, baseline.LAST)
    marks, actions, signals, clocks, releases, cta, halts, trading, instruments, sources = tape
    schedule = {str(day): str(pd.Timestamp(frame.next_scheduled_session.iat[0]).date())
                for day, frame in signals.items()}
    if len(clocks) != 253 or set(signals) != set(study) or len(signals) != 12:
        raise ValueError('Изменился принятый календарь 2021')

    books, rows, availability = {}, {}, {}
    with rights.adapt(), baseline.certified_retry() as retries:
        for label, dates in MASKS.items():
            closed = tuple(str(day) for day in dates)
            if not set(closed) <= set(schedule.values()):
                raise ValueError(f'{label}: маска содержит дату вне расписания исполнения')
            by_date = {day: {key for trade_day, key in trading if trade_day == day} for day in dates}
            if any(not keys for keys in by_date.values()):
                raise ValueError(f'{label}: исходный торговый допуск отсутствует')
            removed = {(day, key) for day, keys in by_date.items() for key in keys}
            masked = (marks, actions, signals, clocks, releases, cta, halts, trading - removed, instruments, sources)
            availability[label] = {
                'excluded_trade_keys': {str(day): len(keys) for day, keys in by_date.items()},
                'excluded_trade_keys_sha256': digest(sorted(removed)),
            }
            removed_keys = {(str(day), key) for day, key in removed}
            halted_keys = {(str(day), key) for day, key in halts if day in dates}
            books[label], rows[label] = {}, {}
            for name, spec in baseline.POLICIES.items():
                before_retry = len(retries)
                book = baseline.normalize(baseline.try_one(name, spec, study, masked, settings))
                books[label][name] = book
                if label == 'control' and book != accepted[name]:
                    raise ValueError(f'{name}: контроль отличается от принятой книги')
                last = book['daily'][-1]['date']
                row = {
                    'status': book['status'], 'metrics_to_last_valued_close': metrics(dated_fields(book, last)),
                    'year_end_nav_usd': book['summary']['terminal_nav_usd'] if book['status'] == 'complete' else None,
                    'accounting': book['accounting'], 'book_sha256': digest(book),
                    'locked_economic_positions_held': sorted({
                        key for daily in book['daily'] for key in daily.get('locked_economic_units', {})
                    }),
                    'access_on_closed_sessions': access_receipt(book, schedule, closed, removed_keys, halted_keys),
                }
                if dates:
                    before_mask = str(max(day for day in clocks if day < min(dates)))
                    control = books['control'][name]
                    expected = dated_fields(control, before_mask)
                    verify_fields(expected, dated_fields(book, before_mask), (label, name, before_mask))
                    short = independently_replay_prefix(name, spec, study, tape, settings, control, schedule,
                                                        before_mask)
                    row['same_before_first_closure'] = {
                        'through': before_mask, 'counts': {field: len(value) for field, value in expected.items()},
                        'sha256': digest(expected), 'independent_short_replay': short,
                    }
                    count_actual = row['metrics_to_last_valued_close']['evaluations']
                    common = metrics(dated_fields(control, last))
                    if common['evaluations'] != count_actual or common['last_close'] != last:
                        raise ValueError(f'{label}/{name}: горизонт контроля расходится')
                    row['same_horizon_difference_vs_control'] = {
                        field: row['metrics_to_last_valued_close'][field] - common[field]
                        for field in ('nav_usd', 'log_growth', 'maximum_drawdown', 'commissions_usd',
                                      'filled_lines', 'traded_notional_over_mean_nav')
                    }
                if book['status'] == 'stopped_with_verified_prefix':
                    row['stop'] = book['stop']
                    row['verified_prefix'] = dated_fields(book, last)
                    row['independent_pre_stop_replay'] = independently_replay_prefix(
                        name, spec, study, masked, settings, book, schedule, last)
                for receipt in retries[before_retry:]:
                    receipt.update(book=name, mask=label)
                rows[label][name] = row

    common_end = min(row['metrics_to_last_valued_close']['last_close']
                     for group in rows.values() for row in group.values())
    return {
        'inputs': [reference, protocol, file_info(Path(__file__)), file_info(baseline.LEDGER_RULE)],
        'first_close': baseline.FIRST, 'planned_last_close': baseline.LAST, 'execution_schedule': schedule,
        'control_matches_accepted_books_exactly': True, 'availability': availability, 'books': rows,
        'common_horizon_last_close': common_end,
        'all_books_same_horizon': {label: {name: metrics(dated_fields(book, common_end, schedule))
                                          for name, book in group.items()} for label, group in books.items()},
        'solver_retries': retries,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Стресс исполнения 2021 разошелся с квитанцией\n')
    else:
        print('Стресс исполнения 2021 совпал')


if __name__ == '__main__':
    main()
