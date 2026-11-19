"""Replay the r4 nominal controls admitting only three evidenced APH liquidation references."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation import s04_r4_aon as aon
from tools.data_foundation import s04_r4_aph as aph
from tools.data_foundation import s04_r4_aph_exit as exit_check
from tools.data_foundation import s04_replay_r4 as r4
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = r4.OUT / 'extended_exits'
PROTOCOL = OUT / 'protocol.json'
BASELINE = r4.OUT / 'replay.json'
ORIGINAL_STOP = '2021-06-02'


def is_aph_stop(row):
    stop = row['unknown']
    return stop and (stop['day'], stop['key'], stop['reason']) == (
        ORIGINAL_STOP, aph.SECURITY, 'missing_fresh_close')


def compare_control(plan, original, inputs, adjusted, references):
    kwargs = {'start': date.fromisoformat(original['start']), 'policy': original['policy'],
              'bps': original['cost_bps']}
    baseline, baseline_orders, baseline_fills, baseline_daily = replay.replay(plan, inputs, **kwargs)
    assert baseline == original, kwargs
    current, orders, fills, daily = replay.replay(plan, adjusted, **kwargs)
    applied = [row for row in fills if (row[0], row[1]) in references]
    if not applied:
        assert not is_aph_stop(original), kwargs
        assert (current, orders, fills, daily) == (baseline, baseline_orders, baseline_fills, baseline_daily)
        return {'baseline': baseline, 'conditional_liquidation': current, 'sale': None}

    (day, key, amount, price, fee), = applied
    assert amount < 0 and not any((fill[0], fill[1]) in references for fill in baseline_fills)
    reference = references[day, key]
    signal = date.fromisoformat(reference['signal_date'])
    limit = Decimal(reference['sale_limit_usd'])
    assert price == Decimal(str(reference['nominal_close_usd'])) and price >= limit
    assert fee == -amount * price * Decimal(kwargs['bps']) / 10000
    scheduled, = [batch for decision, _, batch in baseline_orders if decision == signal]
    assert (key, amount, limit) in scheduled
    prefixes = {}
    for label, before, after in (('orders', baseline_orders, orders), ('fills', baseline_fills, fills),
                                 ('daily', baseline_daily, daily)):
        left = [row for row in before if row[0] < day]
        right = [row for row in after if row[0] < day]
        assert left == right
        prefixes[label] = len(left)
    baseline_nav, = [row[1] for row in baseline_daily if row[0] == day]
    sale_nav, = [row[1] for row in daily if row[0] == day]
    assert abs(baseline_nav - sale_nav - fee) < Decimal('1e-22')
    if is_aph_stop(original):
        assert -amount == Decimal(original['unknown']['held_units'])
        assert current['last_completed_session'] > original['last_completed_session']
        assert not is_aph_stop(current)
    return {'baseline': baseline, 'conditional_liquidation': current,
            'unchanged_prefix': prefixes, 'sale': {
                **reference, 'shares': int(-amount), 'fee_usd': str(fee),
                'gross_usd': str(-amount * price), 'baseline_nav_usd': str(baseline_nav),
                'liquidation_nav_usd': str(sale_nav)}}


def load_r4_inputs():
    baseline = load_json(BASELINE)
    inputs = r4.inputs_r3(load_json(r4.BASELINE))
    marks, actions, decisions, clocks, *_ = inputs
    assert aon.apply_aon(marks, actions, clocks, decisions) == baseline['applied_overlays']['aon']
    assert aph.apply_aph(marks, actions) == baseline['applied_overlays']['aph']
    return inputs


def with_liquidations(inputs, references):
    trade_keys = inputs[7]
    assert trade_keys.isdisjoint(references)
    return inputs[:7] + (trade_keys | references.keys(),) + inputs[8:]


def initialize_worker(plan, references):
    global worker_args
    inputs = load_r4_inputs()
    worker_args = plan, inputs, with_liquidations(inputs, references), references


def run_worker(row):
    plan, inputs, adjusted, references = worker_args
    with localcontext() as context:
        context.prec = 40
        return compare_control(plan, row, inputs, adjusted, references)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, default=1)
    args = parser.parse_args()
    protocol = load_json(PROTOCOL)
    plan = load_json(replay.PROTOCOL)
    baseline = load_json(BASELINE)
    inputs = load_r4_inputs()
    files = inputs[-1]
    evidence = exit_check.verified_exits(inputs, plan)
    references = {(date.fromisoformat(row['date']), aph.SECURITY): row for row in evidence}
    prior_short = load_json(exit_check.OUT)
    assert evidence == prior_short['sale_references']
    assert set(references) == {(day, aph.SECURITY) for day in exit_check.SIGNALS}
    adjusted = with_liquidations(inputs, references)
    first_sale = min(evidence, key=lambda row: row['date'])['date']
    selected = [index for index, row in enumerate(baseline['runs'])
                if row['last_completed_session'] >= first_sale]
    priority = sorted(selected, key=lambda index: (bool(is_aph_stop(baseline['runs'][index])), index),
                      reverse=True)
    paired = {}
    print(f'Loaded r4 with {len(references)} verified APH liquidation references', flush=True)

    def record(index, pair):
        paired[index] = pair
        row = pair['baseline']
        sold = pair['sale'] and pair['sale']['shares']
        print(row['start'], row['policy'], row['cost_bps'], 'sold', sold,
              'through', pair['conditional_liquidation']['last_completed_session'], flush=True)

    if args.workers == 1:
        with localcontext() as context:
            context.prec = 40
            for index in priority:
                record(index, compare_control(plan, baseline['runs'][index], inputs, adjusted, references))
    else:
        with ProcessPoolExecutor(max_workers=args.workers, initializer=initialize_worker,
                                 initargs=(plan, references)) as pool:
            futures = {pool.submit(run_worker, baseline['runs'][index]): index for index in priority}
            for future in as_completed(futures):
                record(futures[future], future.result())

    pairs = [paired[index] for index in selected]
    runs = []
    for index, row in enumerate(baseline['runs']):
        if index in paired:
            row = paired[index]['conditional_liquidation']
        else:
            assert row['unknown']['day'] < first_sale
        runs.append(row)
    assert len(runs) == len(baseline['runs']) == 32
    assert sum(bool(is_aph_stop(pair['baseline'])) for pair in pairs) == 10
    common = []
    for group in baseline['comparisons']:
        same_start = [row for row in runs if row['start'] == group['start']]
        assert len(same_start) == 4
        common.append({'start': group['start'], 'baseline_marks': group['r4_common_daily_marks'],
                       'liquidation_marks': min(row['daily_marks'] for row in same_start),
                       'baseline_end': group['r4_last_good_session'],
                       'liquidation_end': min(row['last_completed_session'] for row in same_start)})
    inherited = load_json(r4.BASELINE)
    ap_manifest = aph.OUT / 'verification.json'
    aph_verification = load_json(ap_manifest)
    sources = {*files, BASELINE, r4.BASELINE, r4.PROTOCOL, PROTOCOL, replay.PROTOCOL,
               aon.SOURCE, aph.OVERLAY, ap_manifest, exit_check.OUT,
               exit_check.r2.EXECUTIONS, exit_check.EXIT_FINRA, exit_check.EXIT_HALT,
               *(replay.ROOT / row['path'] for row in [*inherited['inputs'], *aph_verification['inputs']]),
               *(path for path in (aph.OUT / 'cta').glob('*') if path.is_file())}
    statuses = Counter(row['unknown']['reason'] for row in runs if row['unknown'])
    save_json(OUT / 'replay.json', {
        'protocol': protocol['id'], 'sale_references': evidence, 'paired_controls': pairs, 'runs': runs,
        'early_stops_not_rerun': len(runs) - len(pairs),
        'initial_aph_stops': 10, 'remaining_aph_stops': sum(bool(is_aph_stop(row)) for row in runs),
        'initial_full_runs': baseline['full_runs'],
        'full_runs': sum(row['unknown'] is None for row in runs),
        'remaining_stops': dict(statuses), 'common_paths': common,
        'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
        'inputs': [file_info(path) for path in sorted(sources)],
        'code': [file_info(Path(module)) for module in (__file__, replay.__file__, r4.__file__, aon.__file__,
                                                        aph.__file__, exit_check.__file__)],
    })


if __name__ == '__main__':
    main()
