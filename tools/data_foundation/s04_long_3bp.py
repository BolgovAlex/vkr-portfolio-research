"""Repeat pinned S04 cash accounting at the current research commission."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal as D, localcontext
from pathlib import Path
import csv

from tools.data_foundation import s04_r4_cash_series as terms
from tools.data_foundation import s04_r4_extended_exits as prior
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/long_3bp'
PROTOCOL = OUT / 'protocol.json'
by_start = prior.replay


def run(plan, inputs, references, first, policy, fee_bps, common_end):
    with localcontext() as ctx:
        ctx.prec = 40
        result, orders, fills, daily = by_start.replay(plan, inputs, start=date.fromisoformat(first),
                                                       policy=policy, bps=fee_bps)
        schedule = {inputs[2][signal].next_scheduled_session.unique()[0].date(): batch
                    for signal, _, batch in orders}
        assert len(schedule) == len(orders)
        receipt = []
        for day, key, units, price, fee in fills:
            assert fee == abs(units * price) * D(fee_bps) / 10000
            matched = [(order_units, limit) for name, order_units, limit in schedule[day] if name == key]
            (order_units, limit), = matched
            assert units == order_units
            assert price <= limit if units > 0 else price >= limit
            if (day, key) in references:
                assert units < 0 and price == D(str(references[day, key]['nominal_close_usd']))
                receipt.append({'day': day.isoformat(), 'qty': int(units), 'close_usd': str(price),
                                'fee_usd': str(fee)})
        assert D(result['total_fees_usd']) == sum((row[-1] for row in fills), D(0))
        assert daily[0][0].isoformat() == first and daily[0][1] == D(plan['initial_capital_usd'])
        assert daily[-1][0].isoformat() <= common_end
        return result, orders, fills, daily, receipt


def summary(daily, end):
    values = [row[1] for row in daily if row[0] <= end]
    peak = values[0]
    max_drawdown = D(0)
    for nav in values:
        peak = max(peak, nav)
        max_drawdown = max(max_drawdown, 1 - nav / peak)
    return {'marks': len(values), 'initial_nav_usd': str(values[0]), 'terminal_nav_usd': str(values[-1]),
            'net_return': float(values[-1] / values[0] - 1), 'max_drawdown': float(max_drawdown)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    protocol = load_json(PROTOCOL)
    plan = load_json(ROOT / protocol['base_protocol'])
    assert protocol['risky_weight'] == plan['risky_weight']
    inputs = prior.load_r4_inputs()
    taken = load_json(prior.exit_check.OUT)['sale_references']
    assert prior.exit_check.verified_exits(inputs, plan) == taken
    references = {(date.fromisoformat(row['date']), prior.aph.SECURITY): row for row in taken}
    for term_path, count in [(terms.early.TERMS, 5), (terms.TERMS, 9),
                             (terms.ALTRIA, 1), (terms.AGILENT, 1)]:
        assert terms.r3.apply_cash(inputs[1], term_path) == {'added': count}
    inputs = prior.with_liquidations(inputs, references)
    cases = [(first, policy) for first in plan['restart_first_signals'] for policy in plan['controls']]
    sessions, end = sorted(inputs[3]), plan['last_session']
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {case: pool.submit(run, plan, inputs, references, *case, protocol['cost_bps'], end)
                   for case in cases}
        results = {case: future.result() for case, future in futures.items()}

    payload = []
    with (OUT / 'daily.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['start', 'policy', 'date', 'nav_usd', 'positions', 'pending_claims', 'in_common_prefix'])
        for first in plan['restart_first_signals']:
            pair = {policy: results[first, policy] for policy in plan['controls']}
            common = min(path[3][-1][0] for path in pair.values())
            for policy, (result, _, fills, daily, receipt) in pair.items():
                assert [row[0] for row in daily] == [day for day in sessions if date.fromisoformat(first) <= day <= daily[-1][0]]
                writer.writerows((first, policy, *row, row[0] <= common) for row in daily)
                payload.append({**result, 'common_end': common.isoformat(), 'complete': daily[-1][0].isoformat() == end,
                                'common': {**summary(daily, common),
                                           'fees_usd': str(sum((row[-1] for row in fills if row[0] <= common), D(0)))},
                                'aph_sales': receipt})
            print(first, common, flush=True)
    with (OUT / 'fills.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['start', 'policy', 'date', 'security_id', 'units', 'close_usd', 'fee_usd'])
        writer.writerows((*case, *row) for case, path in results.items() for row in path[2])
    sources = {PROTOCOL, prior.exit_check.OUT, ROOT / protocol['base_protocol'], terms.early.TERMS,
               terms.TERMS, terms.ALTRIA, terms.AGILENT, *inputs[-1], prior.BASELINE, prior.r4.PROTOCOL,
               terms.BASELINE}
    code = [__file__, by_start.__file__, prior.__file__, terms.r3.__file__, prior.r4.__file__, terms.__file__]
    save_json(OUT / 'result.json', {'protocol': protocol['id'], 'runs': payload, 'reserved_outcomes_read': False,
               'inputs': [file_info(Path(path)) for path in sorted(sources)],
               'outputs': [file_info(OUT / f'{name}.csv') for name in ('daily', 'fills')],
               'code': [file_info(Path(path)) for path in code]})


if __name__ == '__main__':
    main()
