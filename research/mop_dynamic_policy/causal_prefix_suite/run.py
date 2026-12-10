"""Check explicit temporal boundaries for all 15 stored 2019–2021 policy prefixes."""

import argparse
from contextlib import nullcontext
from dataclasses import replace
from datetime import date
import hashlib
import json
from pathlib import Path

import pandas as pd

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.transfer_annual_2019 import run as older
from research.mop_dynamic_policy.transfer_annual_2021 import run as later
from research.mop_dynamic_policy.transfer_annual_2021.run import normalize, try_one
from research.mop_dynamic_policy.transfer_inputs_2021.gaps import restore
from research.mop_dynamic_policy.transfer_inputs_2021.run import LEDGER_RULE, RULE
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_rights, source_tape
from research.mop_dynamic_policy.transfer_replay_2021.run import POLICIES, certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
MOP = HERE.parent
SOURCES = {
    2019: MOP / 'transfer_annual_2019/result.json',
    2020: MOP / 'nominal_backtest/result.json',
    2021: MOP / 'transfer_annual_2021/result.json',
}
RISK_2020 = MOP / 'nominal_backtest/slippage_sensitivity/result.json'


def clip_inputs(source, settings, deadline):
    marks, events, signals, clocks, releases, cta, halts, tradable, universe, files = source
    def by_date(values):
        return {day: value for day, value in values.items() if day <= deadline}
    clipped = (
        marks.loc[marks.index.get_level_values('date') <= pd.Timestamp(deadline), :].copy(),
        by_date(events), signals, by_date(clocks), by_date(releases), {key: value for key, value in cta.items() if key[0] <= deadline},
        {(day, key) for day, key in halts if day <= deadline},
        {(day, key) for day, key in tradable if day <= deadline},
        universe, files,
    )
    tape, plan = nominal.gate.through(clipped, settings, deadline)
    if tape[0].index.get_level_values('date').max().date() != deadline or max(tape[3]) != deadline:
        raise ValueError(f'Входной срез не закончился в {deadline}')
    return tape, plan


def receipt_digest(data):
    fields = {key: data[key] for key in ('signals', 'submitted', 'fills', 'daily')}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def verify_case(book, reference, end, sessions):
    if (book.get('status') != 'complete' or len(book['signals']) != 2 or len(book['submitted']) != 2
            or len(book['daily']) != sessions or book['daily'][-1]['date'] != str(end)
            or nominal.D(book['accounting']['maximum_nav_error_usd']) != 0):
        raise ValueError('Короткий денежный счет обязан дать ровно две заявки и все дневные оценки')
    nominal.verify_prefix(reference, book)
    return {'daily_marks': sessions, 'decisions': 2, 'fills': len(book['fills']),
            'last_mark': str(end), 'independent_nav_error_usd': book['accounting']['maximum_nav_error_usd'],
            'trace_sha256': receipt_digest(book)}


def compute(references, source, settings, common, context, end, sessions):
    tape, plan = clip_inputs(source, settings, end)
    study = {day: common[day] for day in tape[2]}
    counts = {'nominal_marks': len(tape[0]), 'event_rows': sum(len(rows) for rows in tape[1].values()),
              'signals': len(tape[2]), 'trade_keys': len(tape[7]), 'last_day': str(end)}
    if set(study) != set(tape[2]) or len(study) != 2:
        raise ValueError('Прогнозы должны быть только для двух сигналов')
    output = {}
    with context, certified_retry():
        for name, spec in POLICIES.items():
            book = normalize(try_one(name, spec, study, tape, plan))
            output[name] = verify_case(book, references[name], end, sessions)
    return {'physical_input': counts, 'books': output}


def run():
    rule = load_json(RULE)
    settings = load_json(LEDGER_RULE)
    t19, _ = source_tape(older.FIRST, older.PREFIX, rule)
    t20, s20, *_ = nominal.common_inputs()
    raw21, _ = source_tape(later.FIRST, later.LAST, rule)
    early, base_rights, _ = source_rights(raw21)
    t21, adapted, _ = restore(early, base_rights, end=later.LAST)
    end21 = date(2021, 2, 1)
    prefix_rights = replace(
        adapted,
        spin_offs={key: grant for key, grant in adapted.spin_offs.items() if key[0] <= end21},
        valuation_only=frozenset(key for key in adapted.valuation_only if key[0] <= end21),
        split_fractions={key: child for key, child in adapted.split_fractions.items() if key[0] <= end21},
    )
    future_locked = adapted.locked_ids - prefix_rights.locked_ids
    t21 = (*t21[:8], [item for item in t21[8] if item.instrument_id not in future_locked], t21[9])
    old20 = load_json(SOURCES[2020])['branches'] | {'boosted_risk_10bp': load_json(RISK_2020)['branch']}
    return {
        'inputs': [file_info(path) for path in (*SOURCES.values(), RISK_2020, HERE / 'PROTOCOL.md', Path(__file__))],
        'calendars': {
            2019: compute(load_json(SOURCES[2019])['books'], t19, {**settings, 'first_session': str(older.FIRST)},
                          older.study(), nullcontext(), older.PREFIX, 23),
            2020: compute(old20, t20, s20, nominal.study_scenarios(), nullcontext(), nominal.PREFIX, 23),
            2021: compute(load_json(SOURCES[2021])['books'], t21, {**settings, 'first_session': str(later.FIRST)},
                          later.scenario_inputs(), prefix_rights.adapt(), end21, 21),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Физические префиксы разошлись с квитанцией\n')
    else:
        print('Все 15 физических префиксов совпали')


if __name__ == '__main__':
    main()
