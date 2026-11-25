"""Compare fixed lot reductions at common economic exposure metrics."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
import gzip
import json
from pathlib import Path
import sys

from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
SIBLINGS = HERE.parent


def sibling(published, scratch):
    return (SIBLINGS / published) if (SIBLINGS / published).is_dir() else SIBLINGS / scratch


sys.path[:0] = [str(sibling(published, scratch)) for published, scratch in (
    ('replay', 'round4_replay'), ('route', 'round4_route'), ('market', 'round4_market')
)]
import harness
import historical
import reconstruct
from route import GRID, dispatch_packet, gross_buy_reservation, normalize


class StaticRouter:
    def __init__(self, base):
        self.base = base

    def select(self, *, signal, method, mode, held, prices, nav, cash, fee, orders, law):
        initial = tuple(orders)
        normalize(held, initial, nav, cash, fee)
        if initial:
            packet = dispatch_packet(initial, cash, fee)
            choices, full = self.base.h43.fixed_dispatches(packet, GRID, self.base.h38)
            lots = choices[mode][1]['orders_whole_lots']
        else:
            full, lots = D(0), {}
        submitted = [(issue, D(lots[issue]), limit) for issue, _, limit in initial if issue in lots]
        reserve = gross_buy_reservation(submitted, fee)
        assert reserve <= D(mode) * full <= cash
        return submitted, {'signal': signal, 'method': method, 'submitted_ratio': mode,
                           'market_scenarios_required': False, 'gross_buy_reservation_usd': str(reserve)}


def metrics(ledger):
    equity = [D(str(row['marked_positions_usd'])) / D(str(row['nav_usd'])) for row in ledger]
    return {
        'terminal_nav_usd': str(ledger[-1]['nav_usd']),
        'maximum_drawdown': str(max(D(str(row['drawdown'])) for row in ledger)),
        'average_daily_marked_equity_fraction': str(sum(equity) / len(equity)),
    }


def run(args):
    source = args.year_end
    assert historical.sha(source) == historical.ARCHIVE_HASH
    year_end = json.loads(gzip.decompress(source.read_bytes()))
    joint_path = args.h48
    with (gzip.open(joint_path, 'rt') if joint_path.suffix == '.gz' else joint_path.open()) as stream:
        joint = json.load(stream)
    assert joint['common_daily_marks'] == 126
    modules = harness.fixture_modules(args.repository)
    arch = args.root / '.research_work/long_history'
    prices, _ = reconstruct.build(
        archive=arch / 'prices/johnbrick_prices.parquet',
        halts=arch / 'universe/source/johnbrick_no_trade_days.csv',
        risk_inputs=args.inputs, market_inputs=args.market_inputs, trade_dates=args.trade_dates,
        overlay=historical.overlays(year_end), instrument=modules[2].Instrument)
    static = StaticRouter(harness.risk_router(args.repository))
    outcomes = {}
    for method in harness.METHODS:
        book = year_end['pvh_cases']['2020-03-19']['methods'][method]
        targets = historical.fixed_targets(book, prices[2])
        known = joint['outcomes'][method]
        variants = {}
        for ratio in GRID:
            state, _ = harness.run_fixed(prices, joint['settings'], method, targets,
                                         module_set=modules, mode=ratio, router=static)
            trace, accounting, daily = state
            assert trace[0]['unknown'] is None and len(daily) == 126
            variants[ratio] = {**metrics(daily), 'fee_usd': str(accounting['fees_usd']),
                               'turnover_usd': str(accounting['traded_notional_usd'])}
            if ratio in ('0.75', '1.00'):
                mode = 'static_75' if ratio == '0.75' else 'original'
                expected = known['ledgers'][mode]
                assert [str(row['date']) for row in daily] == [row['date'] for row in expected['daily_common']]
                for row, reference in zip(daily, expected['daily_common'], strict=True):
                    assert D(row['nav_usd']) == D(reference['nav_usd'])
        route_ledger = known['ledgers']['joint_h45']['daily_common']
        joint_summary = metrics(route_ledger)
        nav, dd = D(joint_summary['terminal_nav_usd']), D(joint_summary['maximum_drawdown'])
        dominates = [
            ratio for ratio, v in variants.items()
            if D(v['terminal_nav_usd']) > nav and D(v['maximum_drawdown']) <= dd
        ]
        outcomes[method] = {'fixed_grid': variants, 'joint_h45': joint_summary,
                            'fixed_sizes_with_higher_nav_and_no_larger_drawdown': dominates}
    return {'study': 'H49', 'post_h48_diagnostic': True, 'market_marks': 126,
            'h48_receipt': historical.sha(joint_path),
            'protocol_sha256': historical.sha(HERE / 'protocol.json'), 'outcomes': outcomes}


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--repository', type=Path, default=historical.REPOSITORY)
    p.add_argument('--root', type=Path, default=historical.WORK / 'archive_root')
    p.add_argument('--inputs', type=Path, default=historical.RISK_INPUTS)
    p.add_argument('--market-inputs', type=Path, default=historical.MARKET_INPUTS)
    p.add_argument('--trade-dates', type=Path, default=historical.RELEASES)
    p.add_argument('--year-end', type=Path, default=historical.ARCHIVE)
    p.add_argument('--h48', type=Path, required=True)
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    with threadpool_limits(limits=1), localcontext() as ctx:
        ctx.prec = 40
        result = run(args)
    payload = json.dumps(result, indent=2) + '\n'
    output = HERE / 'result.json'
    if args.check:
        assert output.read_text() == payload
    else:
        output.write_text(payload)
    print(json.dumps(result['outcomes'], indent=2))


if __name__ == '__main__':
    main()
