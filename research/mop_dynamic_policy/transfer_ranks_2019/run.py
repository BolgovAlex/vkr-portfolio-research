"""Reproduce the dependent monthly ranks of the twelve fixed 2019 baskets."""

import argparse
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from research.mop_dynamic_policy.monthly_rank_tape import verify as archive
from research.mop_dynamic_policy.transfer_ranks_2021.run import identity_audit, scenarios


HERE = Path(__file__).resolve().parent
AUDIT = HERE.parent / 'transfer_inputs_2019/result.json'


def schedule_for(calendar):
    signals = json.loads(AUDIT.read_text(encoding='utf-8'))['signals']
    mapper = dict(calendar)
    schedule = {}
    for label, row in sorted(signals.items()):
        stamp = date.fromisoformat(label)
        ids = sorted(row['basket']['ids'])
        if str(mapper[stamp]) != row['execution'] or len(set(ids)) != 16:
            raise ValueError(f'Не сошлась корзина 2019 {stamp}')
        schedule[stamp] = ids
    if len(schedule) != 12 or min(schedule) != date(2018, 12, 31) or max(schedule) != date(2019, 11, 29):
        raise ValueError('Ожидались назначенные корзины календаря 2019')
    return schedule


def calculate(snapshot):
    calendar = archive.execution_calendar()
    schedule = schedule_for(calendar)
    with TemporaryDirectory(prefix='vkr-ranks-2019-') as temp, duckdb.connect() as connection:
        inputs = archive.verify_members(snapshot, Path(temp))
        mapped, prices = archive.prepare_prices(connection, Path(temp), schedule, calendar)
        reports = {
            str(day): scenarios(day, ids, mapped[day], prices, calendar)
            for day, ids in schedule.items()
        }
        identity = identity_audit(connection, reports, calendar)
    return {
        'inputs': inputs | {'snapshot': archive.digest(snapshot), '2019_audit': archive.digest(AUDIT),
                            'run': archive.digest(Path(__file__)), 'protocol': archive.digest(HERE / 'PROTOCOL.md')},
        'signals': reports, 'historical_identity': identity,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, default=str) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Ранги 2019 разошлись с квитанцией\n')
    else:
        print('Месячные ранги на 12 сигналах 2019 совпали')


if __name__ == '__main__':
    main()
