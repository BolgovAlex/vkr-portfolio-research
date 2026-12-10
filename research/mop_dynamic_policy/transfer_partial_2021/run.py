"""Replay legal quantity caps with 2021 Nasdaq auction observations and S04 accounting."""

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.nominal_backtest.partial_replay import run as partial
from research.mop_dynamic_policy.transfer_annual_2021.run import scenario_inputs
from research.mop_dynamic_policy.transfer_inputs_2021.gaps import restore
from research.mop_dynamic_policy.transfer_inputs_2021.run import FIRST, LAST, LEDGER_RULE, RULE
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_rights, source_tape
from research.mop_dynamic_policy.transfer_replay_2021.run import certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
VOLUMES = HERE.parent / 'transfer_auction_inputs_2021/result.json'
REFERENCE = HERE.parent / 'transfer_annual_2021/result.json'
SECOND_EXECUTION = date(2021, 2, 1)


def tape():
    raw, _ = source_tape(FIRST, LAST, load_json(RULE))
    early, rights, _ = source_rights(raw)
    restored, all_rights, _ = restore(early, rights, end=LAST)
    actions = {day: dict(rows) for day, rows in restored[1].items()}
    for day, key in all_rights.spin_offs:
        old = early[1][day][key]
        if not old.basis_failure or key in actions.get(day, {}):
            raise ValueError(f'Исходное состояние выделения изменилось {day} {key}')
        # The separate cap verifier does not reconcile locked spin-off shares yet.
        actions.setdefault(day, {})[key] = old._replace(event_status='partial_replay_spin_off_rights_require_check')
    combined = (restored[0], actions, *restored[2:])
    settings = {**load_json(LEDGER_RULE), 'first_session': str(FIRST)}
    return nominal.gate.through(combined, settings, LAST)


def calculate():
    inputs, settings = tape()
    trial, trial_settings = nominal.gate.through(inputs, settings, SECOND_EXECUTION)
    references = load_json(REFERENCE)['books']
    study = scenario_inputs()
    dates = partial.execution_dates(inputs)
    volumes = {date.fromisoformat(day): value for day, value in load_json(VOLUMES)['closing_cross_shares'].items()}
    if (set(volumes) != set(dates.values()) or set(study) != set(inputs[2]) or len(inputs[3]) != 253
            or any(type(size) is not int or size < 0 for rows in volumes.values() for size in rows.values())):
        raise ValueError('Несовпадение дат, прогнозов или объемов 2021')
    books, causal = {}, {}
    with certified_retry() as retries:
        for branch in partial.BRANCHES:
            baseline = None
            variants = {}
            for label, denominator in partial.DENOMINATORS.items():
                previous_retries = len(retries)
                caps = partial.execution_caps(volumes, denominator)
                book = partial.replay(branch, study, inputs, settings, caps)
                prefix = partial.replay(branch, study, trial, trial_settings, caps)
                nominal.verify_prefix(book, prefix)
                if label == 'uncapped':
                    baseline = book
                    for field in partial.FIELDS:
                        if partial.encoded(book[field]) != partial.encoded(references[branch][field]):
                            raise ValueError(f'Исходный 2021 счет расходится: {branch} {field}')
                if baseline['submitted'][0] != book['submitted'][0]:
                    raise ValueError('Наблюдаемый объем повлиял на исходный пакет')
                if label == '0.01%':
                    causal[branch] = partial.causal_probe(branch, study, trial, trial_settings,
                                                          volumes, SECOND_EXECUTION, prefix)
                for receipt in retries[previous_retries:]:
                    receipt.update(branch=branch, scenario=label)
                changed = partial.changed_batches(baseline, book)
                account = book['accounting']
                variant = {
                    'accounting': account, 'summary': book.get('summary'), 'execution_status': book['execution_status'],
                    'changed_batches_count': len(changed), 'changed_signal_dates': sorted(changed),
                    'first_prefix': partial.first_pair(prefix, dates),
                    'trace_sha256': {key: sha256(partial.encoded(book[key]).encode()).hexdigest()
                                     for key in ('daily', 'submitted', 'fills', 'signals')},
                    **partial.quantity_changes(book, dates, volumes, caps, inputs),
                }
                if book.get('summary') is not None:
                    variant['nav_difference_vs_uncapped_usd'] = (
                        book['summary']['terminal_nav_usd'] - baseline['summary']['terminal_nav_usd'])
                variants[label] = variant
            books[branch] = variants
    if not any(row['second_execution_changed'] for row in causal.values()):
        raise ValueError('На второй сессии ни одна книга не подверглась изменению объема')
    return {
        'inputs': [file_info(path) for path in (VOLUMES, REFERENCE, Path(partial.__file__),
                                               Path(partial.engine.__file__), Path(partial.verify_ledger.__file__),
                                               HERE / 'PROTOCOL.md', Path(__file__))],
        'books': books, 'causality': causal, 'solver_retries': retries,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Прогон частичных исполнений 2021 разошелся с квитанцией\n')
    else:
        print('Прогон частичных исполнений 2021 совпал')


if __name__ == '__main__':
    main()
