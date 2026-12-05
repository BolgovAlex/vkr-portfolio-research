"""Восстановить исходные заявки и совместные блоки для сигнала 31 марта 2017 года"""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D, ROUND_FLOOR
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.data_foundation import s04_close_replay
from tools.s09 import m03_long_common as common
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
CALENDAR = common.gate.replay.s06_scenarios.CALENDAR
CALENDAR_SHA256 = 'd3e827134a0ea25309a5406c259a0d95a63160e7384d037ecaaa77659da8d838'
CAUSALITY_SHA256 = '2293772c659ea65721e50a7061efccf79d8e496a0ced46fd30e4c1a28797d728'
BASELINE_SHA256 = '910fe69384339bcf9b48a8fae80762d5277501656998843a947098fe3107bc08'
CHUNK_PATHS = 256  # Размер порции в исходной проверке M03 active_independent_assess
NAV_FIELDS = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')


def read_signal(day, execution):
    keys = ['signal_date', 'security_id']
    columns = ['signal_at_utc', 'next_scheduled_session', 'close_nominal_candidate_usd',
               'nominal_mark_admitted', 'latest_anchor_session', 'latest_anchor_published_at_utc']
    filters = [('signal_date', '=', pd.Timestamp(day))]
    marks = pd.read_parquet(s04_close_replay.MARKS, columns=keys + columns, filters=filters)
    features = pd.read_parquet(s04_close_replay.PRICE_FEATURES, columns=keys, filters=filters)
    signal = marks.loc[marks.nominal_mark_admitted].merge(features, on=keys, validate='one_to_one')
    assert len(signal) == 241
    assert signal.next_scheduled_session.eq(pd.Timestamp(execution)).all()
    assert signal.latest_anchor_session.le(pd.Timestamp(day)).all()
    assert signal.latest_anchor_published_at_utc.le(signal.signal_at_utc).all()
    return signal


def build():
    plan = load_json(HERE / 'protocol.json')
    day, execution = (date.fromisoformat(plan[key]) for key in ('signal', 'execution'))
    archive = ROOT / plan['source_archive']
    archive_bytes = archive.read_bytes()
    archive_sha = sha256(archive_bytes).hexdigest()
    assert archive_sha == plan['source_archive_sha256']
    book = json.loads(gzip.decompress(archive_bytes))
    archived_receipts = {row['path']: row for row in book['receipts']}
    equal = book['methods']['equal']
    first_order_day, batch = next((d, orders) for d, orders in equal['orders_common'] if orders)
    assert first_order_day == book['first_common_mark'] == str(day)
    decision = equal['decisions'][first_order_day]
    assert decision['after_trade']['execution_session'] == str(execution)
    account = equal['daily_common'][0]
    cash, unsettled_sales, receivables, positions = (D(account[key]) for key in NAV_FIELDS)
    capital = cash + unsettled_sales + receivables + positions
    assert account['date'] == str(day) and D(account['nav_usd']) == capital
    assert cash == capital == D(decision['signal_nav_usd']) == D(decision['settled_cash_on_signal_usd']) == 100000
    assert unsettled_sales == receivables == positions == account['position_count'] == account['receivable_count'] == 0
    assert not decision['signal_positions']

    release = load_json(common.gate.replay.PROTOCOL)
    scenario_path, allocation_path = (ROOT / release[key] for key in ('s06_protocol', 'path_protocol'))
    source_paths = (s04_close_replay.PROTOCOL, s04_close_replay.MARKS, s04_close_replay.PRICE_FEATURES,
                    common.PROTOCOL, common.gate.PROTOCOL, scenario_path, allocation_path, common.gate.released.MANIFEST)
    receipts = [file_info(path) for path in source_paths]
    assert all(receipt == archived_receipts[receipt['path']] for receipt in receipts)
    settings, rule, allocation, seeds, original_plan = map(load_json, (
        s04_close_replay.PROTOCOL, scenario_path, allocation_path, common.gate.PROTOCOL, common.PROTOCOL,
    ))
    fee_bps = int(original_plan['fee_bps_per_side'])
    assert str(day) == original_plan['first_signal'] and D(settings['initial_capital_usd']) == capital
    assert fee_bps == allocation['fee_bps_per_trade_side'] == 3
    assert (allocation['selection_paths'], allocation['evaluation_paths']) == (768, 4096)
    block, horizon = allocation['block_sessions'], allocation['sessions_per_year']
    assert (block, horizon) == (rule['horizon_sessions'], 252) == (21, 252)
    assert (seeds['selection_seed'], seeds['evaluation_seed']) == (81173, 21169)

    calendar_receipt = file_info(CALENDAR)
    assert calendar_receipt['sha256'] == CALENDAR_SHA256
    calendar = pd.read_csv(CALENDAR, usecols=['date', 'signal_at_utc', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date', verify_integrity=True)
    signal_date = pd.Timestamp(day)
    cut = pd.Timestamp(calendar.at[signal_date, 'signal_at_utc'])
    dates = calendar.loc[:signal_date].tail(rule['historical_sessions'])
    assert calendar.index[calendar.index.get_loc(signal_date) + 1] == pd.Timestamp(execution)
    assert len(dates) == 253 and dates.index[-1] == signal_date
    assert pd.to_datetime(dates.daily_bar_available_at_utc, utc=True).le(cut).all()
    signal = read_signal(day, execution)
    assert signal.signal_at_utc.eq(cut).all()
    names, history = common.scenario_windows({day: signal}, rule, day, execution)[day]
    law = common.gate.replay.blocks(history, rule, recent=False)
    assert history.shape == (253, 241) and law.shape == (232, 241) and law.dtype == np.float64

    start_rows = np.random.default_rng(seeds['selection_seed']).integers(
        0, len(law), size=(allocation['selection_paths'], horizon // block),
    )
    selection_digest = common.gate.ledger_hash(start_rows.tolist())
    assert selection_digest == decision['selection_draws_sha256']
    causality_path = common.OUT / 'raw_causality.json'
    causality_receipt = file_info(causality_path)
    assert causality_receipt['sha256'] == CAUSALITY_SHA256
    causality = next(row for row in load_json(causality_path)['checks'] if row['signal_date'] == str(day))
    assert causality['decision_at_utc'] == cut.isoformat()
    full_law_receipt = {
        'roster_sha256': common.gate.ledger_hash(names),
        'warmup_sha256': sha256(history.tobytes()).hexdigest(),
        'block_law_sha256': sha256(law.tobytes()).hexdigest(),
        'draws_sha256': selection_digest,
    }
    assert all(value == causality['same_window_and_target_receipts'][key] for key, value in full_law_receipt.items())

    quotes = signal.set_index('security_id', verify_integrity=True).close_nominal_candidate_usd
    cap_multiplier = 1 + D(settings['limit_band'])
    ids, orders, baseline = [], [], {}
    for key, quantity, limit in batch:
        qty, mark, limit = D(quantity), D(str(quotes.at[key])), D(limit)
        assert qty == int(qty) and qty > 0 and mark > 0
        assert limit == (mark * cap_multiplier).quantize(D('0.01'), rounding=ROUND_FLOOR)
        ids.append(key)
        orders.append({'security_id': key, 'quantity': int(qty), 'mark_usd': str(mark), 'limit_usd': str(limit)})
        lots = int(qty * D(plan['control_fraction']))
        if lots:
            baseline[key] = lots
    assert len(ids) == len(set(ids)) == 236 and sum(order['quantity'] for order in orders) == 1275
    baseline_budget = sum(baseline.get(order['security_id'], 0) * D(order['mark_usd']) for order in orders)
    baseline_sha = sha256(json.dumps(baseline, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert (len(baseline), sum(baseline.values())) == (218, 860)
    assert baseline_budget == D(plan['marked_budget_usd']) and baseline_sha == BASELINE_SHA256

    order_law = np.ascontiguousarray(law[:, [names.index(key) for key in ids]])
    law_buffer = BytesIO()
    np.savez(law_buffer, block_returns=order_law)
    law_bytes = law_buffer.getvalue()
    source = {
        'signal': str(day), 'execution': str(execution), 'archive_sha256': archive_sha,
        'settings_sha256': receipts[0]['sha256'], 'calendar_sha256': calendar_receipt['sha256'],
        'law_sha256': sha256(law_bytes).hexdigest(), 'baseline_marked_budget_usd': str(baseline_budget),
        'baseline_positive_lots_sha256': baseline_sha, 'capital_usd': str(capital), 'settled_cash_usd': str(cash),
        'fee_bps': fee_bps, 'archive_selection_digest': selection_digest,
        'scenario': {'selection_seed': seeds['selection_seed'], 'evaluation_seed_native': seeds['evaluation_seed'],
                     'block_sessions': block, 'horizon_sessions': horizon, 'chunk_paths': CHUNK_PATHS},
        'orders': orders,
        'evidence': {
            'source_revision': plan['source_revision'], 'archive': plan['source_archive'], 'archive_method': 'equal',
            'signal_at_utc': cut.isoformat(), 'nav_components_usd': {key: account[key] for key in NAV_FIELDS},
            'history_first_session': str(dates.index[0].date()), 'history_last_session': str(dates.index[-1].date()),
            'history_sessions': len(dates), 'history_names': len(names), 'joint_block_count': len(law),
            'archived_orders': len(orders), 'archived_lots': sum(order['quantity'] for order in orders),
            'baseline_positive_names': len(baseline), 'baseline_lots': sum(baseline.values()),
            'full_law_receipt': full_law_receipt,
            'source_receipts': [*receipts, calendar_receipt, causality_receipt],
        },
    }
    return (json.dumps(source, indent=2, allow_nan=False) + '\n').encode(), law_bytes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true', help='Проверить побайтное совпадение обоих файлов')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        json_bytes, law_bytes = build()
    for name, body in [('input.json', json_bytes), ('law.npz', law_bytes)]:
        target = args.output_dir / name
        if args.check:
            if target.read_bytes() != body:
                raise SystemExit(f'Содержимое изменилось: {target}')
        else:
            target.write_bytes(body)
        print(sha256(body).hexdigest(), target)


if __name__ == '__main__':
    main()
