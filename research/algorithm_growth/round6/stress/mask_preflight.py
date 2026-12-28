"""Check that H54's archived trading coverage implies exactly the frozen denial keys."""

from argparse import ArgumentParser
from collections import Counter
import csv
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd


TRADING_STATUS = Path('research/stages/s04/close_acceptance/status')
EXIT_STATUS = Path('research/stages/s04/cash_continuity/exits/exit_execution.csv')
NOMINAL = Path('research/stage_close/s04_causal/nominal_signal_marks.parquet')
TRUE = {'true', '1', 'yes'}


def load(path):
    with gzip.open(path, mode='rt') if path.suffix == '.gz' else path.open() as stream:
        return json.load(stream)


def enabled(row, field):
    return row[field].strip().lower() in TRUE


def eligibility(repo, dates, universe):
    with gzip.open(repo / TRADING_STATUS / 'daily_volume_matches.csv.gz', mode='rt') as stream:
        regular = {(r['day'], r['security_id']) for r in csv.DictReader(stream) if r['day'] in dates}
    with (repo / TRADING_STATUS / 'known_execution_halts.csv').open() as stream:
        halts = {(r['date'], r['security_id']) for r in csv.DictReader(stream)
                 if r['date'] in dates and enabled(r, 'blocks_close')}
    with (repo / EXIT_STATUS).open() as stream:
        exits = [r for r in csv.DictReader(stream) if r['date'] in dates and r['security_id'] in universe]
    additions = {(r['date'], r['security_id']) for r in exits
                 if enabled(r, 'sell_reference_supported') and enabled(r, 'positive_regular_session_volume')}
    halts.update((r['date'], r['security_id']) for r in exits if enabled(r, 'blocks_close'))
    assert regular.isdisjoint(additions)
    return (regular | additions) - halts


def archive_ledgers(native, strict):
    return {
        'moderate': {m: d['arms']['original']['ledger'] for m, d in native['outcomes'].items()},
        'conservative': strict['traces']['control'],
    }


def first_affected(ledger, denied, day, signal):
    orders = [one for stamp, batch in ledger['orders_common'] if stamp == signal for one in batch
              if (day, one[0]) in denied]
    fills = [one for one in ledger['fills_common'] if one[0] == day and tuple(one[:2]) in denied]
    return {
        'date': day,
        'blocked_orders': len(orders),
        'blocked_buy_orders': sum(Decimal(one[1]) > 0 for one in orders),
        'blocked_sell_orders': sum(Decimal(one[1]) < 0 for one in orders),
        'foregone_baseline_fills': len(fills),
        'foregone_baseline_notional_usd': str(sum(abs(Decimal(qty)) * Decimal(price)
                                                 for _, _, qty, price, _ in fills)),
    }


def audit(repo, plan, ledgers, artifact=None):
    marks = pd.read_parquet(repo / NOMINAL, columns=[
        'signal_date', 'next_scheduled_session', 'nominal_mark_admitted', 'security_id',
    ])
    roster = marks.loc[marks['nominal_mark_admitted'] & marks['signal_date'].between(
        pd.Timestamp('2019-12-31'), pd.Timestamp('2020-12-30'))]
    calendar = roster[['signal_date', 'next_scheduled_session']].drop_duplicates().sort_values('signal_date')
    assert len(calendar) == 12 and not calendar['signal_date'].duplicated().any()
    execution_to_signal = {str(pd.Timestamp(d).date()): str(pd.Timestamp(t).date())
                           for t, d in calendar.itertuples(index=False, name=None)}
    executions = list(execution_to_signal)
    dates = {executions[i - 1] for sc in plan['scenarios'].values() for i in sc['ordinals']}
    eligible = eligibility(repo, dates, set(roster['security_id']))
    report = {'eligible_by_date': dict(sorted(Counter(d for d, _ in eligible).items())), 'scenarios': {}}
    for name, spec in plan['scenarios'].items():
        selected = {executions[i - 1] for i in spec['ordinals']}
        denied = {(d, i) for d, i in eligible if d in selected and (
            spec['fraction'] == '1' or int(sha256(f"{spec['salt']}:{i}".encode()).hexdigest(), 16) % 5 == 0
        )}
        if artifact is not None:
            got = artifact['setup'][name]
            assert sorted(selected) == sorted(got['selected_execution_dates'])
            assert set(map(tuple, got['denied_rows'])) == denied
        if not selected:
            continue
        first = min(selected)
        metrics = {}
        for profile, books in ledgers.items():
            for method, book in books.items():
                tag = f'{profile}/{method}'
                metrics[tag] = first_affected(book, denied, first, execution_to_signal[first])
                if artifact is not None and tag in artifact['outcomes'] and name in artifact['outcomes'][tag]:
                    observed = artifact['outcomes'][tag][name]['first_affected']
                    # First pre-treatment instructions and initial fills come from the pinned controls.
                    assert observed.keys() == metrics[tag].keys()
                    assert Decimal(observed['foregone_baseline_notional_usd']) == Decimal(
                        metrics[tag]['foregone_baseline_notional_usd'])
                    assert {k: v for k, v in observed.items() if not k.endswith('_usd')} == {
                        k: v for k, v in metrics[tag].items() if not k.endswith('_usd')
                    }
        report['scenarios'][name] = {
            'denials_by_date': dict(sorted(Counter(d for d, _ in denied).items())),
            'distinct_denied_issues': len({i for _, i in denied}),
            'first_affected': metrics,
        }
    return report


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ('repository', 'protocol', 'h53', 'strict'):
        cli.add_argument('--' + name, type=Path, required=True)
    cli.add_argument('--result', type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.repository, load(args.protocol), archive_ledgers(load(args.h53), load(args.strict)),
                           load(args.result) if args.result else None), indent=2))


if __name__ == '__main__':
    main()
