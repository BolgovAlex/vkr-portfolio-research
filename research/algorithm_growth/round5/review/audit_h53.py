"""Audit the native H53 ledgers and explicitly distinguish annual loss from VaR."""

import argparse
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path

from audit_archive import audit, settlement_dates
from audit_h50 import settlements_and_scheduled_trades

D = Decimal


def review(result, archive, dates):
    common = result['common_marks']
    last = result['last']
    assert result['archived_targets_used_for_orders'] is False
    assert result['archived_gate_status_used_for_orders'] is False
    values = {}
    for method, summary in result['outcomes'].items():
        values[method] = {}
        for mode, case in summary['arms'].items():
            ledger = case['ledger']
            daily = ledger['daily_common']
            assert len(daily) == common and daily[-1]['date'] == last
            found = audit({**ledger, 'decisions': settlements_and_scheduled_trades(ledger)}, dates)
            assert D(found['terminal_nav_usd']) == D(case['terminal_nav_usd'])
            if mode == 'original' and summary['archive_parity']['all_numeric_exact']:
                for key, a in ledger.items():
                    prior = archive[method][key]
                    assert a == prior[:len(a)]
            formulas = result.get('annual_realized_losses')
            if formulas is not None and common > 252:
                year = formulas[method][mode]
                assert year['session_intervals'] == 252
                assert year['terminal_date'] == daily[252]['date'] == '2020-12-30'
                nav_start = D(daily[0]['nav_usd'])
                expected = nav_start - D(daily[252]['nav_usd'])
                assert D(year['terminal_loss_usd']) == expected
                assert D(year['terminal_loss_fraction']) == expected / nav_start
                assert year['observed_exceeds_10pct'] == (expected > D('.10') * nav_start)
                assert year['observed_exceeds_25pct'] == (expected > D('.25') * nav_start)
                found['calculated_realized_252_session_loss'] = str(expected)
            values[method][mode] = found
    return values


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--result', type=Path, required=True)
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--calendars', type=Path, required=True)
    args = p.parse_args()
    read = lambda path: json.loads(gzip.decompress(path.read_bytes()))
    source = read(args.archive)['pvh_cases']['2020-03-19']['methods']
    with localcontext() as money:
        money.prec = 40
        values = review(read(args.result), source, settlement_dates(args.calendars))
    print(json.dumps(values, indent=2))


if __name__ == '__main__':
    main()
