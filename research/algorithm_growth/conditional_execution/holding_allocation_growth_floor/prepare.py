"""Восстановить два денежных пакета equal и их совместные блоки S06"""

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
from tools.s09 import partial_fill_envelope as core
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
GATE = core.gate
CALENDAR = GATE.replay.s06_scenarios.CALENDAR
ARCHIVE_SHA256 = '4e41c3fcc844ca1ac9ac143b5e748c3896e66e0490ec59b0529dacf3ae2310ab'
NAV_FIELDS = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
EXPECTED = {
    '2019-12-31': {
        'stem': 'dec2019', 'execution': '2020-01-02', 'ordinal': 0, 'nav': '100000',
        'order_count': 249, 'total_lots': 981, 'baseline_names': 195, 'baseline_lots': 620, 'budget': '32300.32',
        'baseline_sha256': '14f463ca2f6c2b20382125dc510a88f19b42ba821fe9ba1f064d7764467ddbe6',
    },
    '2020-06-30': {
        'stem': 'jun2020', 'execution': '2020-07-01', 'ordinal': 6, 'nav': '83688.275965',
        'order_count': 204, 'total_lots': 608, 'baseline_names': 113, 'baseline_lots': 349, 'budget': '9305.76',
        'baseline_sha256': '4ffd334cebc26082cff5fed16f267b4fd9666c9cf3001f7122801e3b71127198',
    },
}


def first_cash_buys(trace):
    candidates, audit = {}, []
    for day, batch in sorted(trace['orders_common']):
        decision = trace['decisions'][day]
        buy_count = sum(D(quantity) > 0 for _, quantity, _ in batch)
        position_count = len(decision['signal_positions'])
        cash_equals_nav = D(decision['settled_cash_on_signal_usd']) == D(decision['signal_nav_usd'])
        audit.append({'signal': day, 'orders': len(batch), 'buy_orders': buy_count,
                      'positions': position_count, 'cash_equals_nav': cash_equals_nav})
        if batch and buy_count == len(batch) and position_count == 0 and cash_equals_nav:
            candidates[day] = (batch, audit.copy())
            if len(candidates) == len(EXPECTED):
                break
    assert tuple(candidates) == tuple(EXPECTED)
    return candidates


def signal_input(day, execution, expected, settings, rule, book, calendar):
    source, windows = GATE.shared_inputs(settings, rule, execution)
    assert {str(d): len(names) for d, (names, _) in windows.items()} == {
        d: size for d, size in book['roster_by_signal'].items() if d <= str(day)
    }
    signal_order = tuple(windows)
    assert signal_order == tuple(sorted(signal_order)) and signal_order[-1] == day
    assert signal_order.index(day) == expected['ordinal']
    names, history = windows[day]
    stamp = pd.Timestamp(day)
    cut = pd.Timestamp(calendar.at[stamp, 'signal_at_utc'])
    sessions = calendar.loc[:stamp].tail(rule['historical_sessions'])
    assert len(sessions) == history.shape[0] == 253 and history.shape[1] == len(names)
    assert sessions.index[-1] == stamp and calendar.index[calendar.index.get_loc(stamp) + 1] == pd.Timestamp(execution)
    assert pd.to_datetime(sessions.daily_bar_available_at_utc, utc=True).le(cut).all()
    signal = source[2][day]
    assert signal.signal_at_utc.eq(cut).all() and signal.next_scheduled_session.eq(pd.Timestamp(execution)).all()
    return names, history, signal.set_index('security_id', verify_integrity=True).close_nominal_candidate_usd, {
        'signal_at_utc': cut.isoformat(), 'history_first_session': str(sessions.index[0].date()),
        'history_last_session': str(day), 'history_sessions': len(sessions), 'history_names': len(names),
        'ordinal': expected['ordinal'], 'signal_prefix': [str(value) for value in signal_order],
    }


def build():
    plan = load_json(core.CONFIG)['archived_case']
    assert (plan['signal'], plan['execution']) == ('2019-12-31', '2020-01-02')
    assert plan['pvh_branch'] == '2020-03-03' and plan['policy'] == 'equal'
    archive_bytes = (ROOT / plan['archive']).read_bytes()
    assert sha256(archive_bytes).hexdigest() == ARCHIVE_SHA256
    book = json.loads(gzip.decompress(archive_bytes))
    assert book['first_session'] == plan['signal']
    trace = book['pvh_cases'][plan['pvh_branch']]['methods'][plan['policy']]
    starts = first_cash_buys(trace)
    account = {row['date']: row for row in trace['daily_common'] if row['date'] in starts}

    released = load_json(GATE.replay.PROTOCOL)
    settings_path, rule_path, allocation_path = (ROOT / released[key] for key in ('s04_protocol', 's06_protocol', 'path_protocol'))
    settings, rule, allocation, seeds = map(load_json, (settings_path, rule_path, allocation_path, GATE.PROTOCOL))
    paths = (settings_path, rule_path, allocation_path, GATE.PROTOCOL, GATE.replay.PROTOCOL, CALENDAR,
             GATE.released.MANIFEST, s04_close_replay.MARKS, s04_close_replay.PRICE_FEATURES)
    receipts = {path: file_info(path) for path in paths}
    archived_receipts = {row['path']: row for row in book['receipts']}
    assert all(receipt == archived_receipts[receipt['path']] for receipt in receipts.values())
    fee = int(settings['commission_bps_per_side'])
    block, horizon = allocation['block_sessions'], allocation['sessions_per_year']
    assert fee == allocation['fee_bps_per_trade_side'] == 3
    assert (block, horizon) == (rule['horizon_sessions'], 252) == (21, 252)
    assert (allocation['selection_paths'], allocation['evaluation_paths'], plan['evaluation_chunk_paths']) == (768, 4096, 256)
    assert (seeds['selection_seed'], seeds['evaluation_seed']) == (81173, 21169)
    calendar = pd.read_csv(CALENDAR, usecols=['date', 'signal_at_utc', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date', verify_integrity=True)

    artifacts = {}
    for key, (batch, audit) in starts.items():
        expected = EXPECTED[key]
        execution = date.fromisoformat(expected['execution'])
        decision = trace['decisions'][key]
        assert decision['after_trade']['execution_session'] == str(execution)
        nav_components = {field: D(account[key][field]) for field in NAV_FIELDS}
        cash = nav_components['settled_cash_usd']
        nav = sum(nav_components.values())
        assert all(nav_components[field] == 0 for field in NAV_FIELDS[1:])
        assert nav == D(account[key]['nav_usd']) == D(decision['signal_nav_usd']) == D(expected['nav'])
        assert cash == nav == D(decision['settled_cash_on_signal_usd'])
        assert account[key]['position_count'] == account[key]['receivable_count'] == 0

        names, history, quotes, evidence = signal_input(date.fromisoformat(key), execution, expected, settings, rule, book, calendar)
        law = GATE.replay.blocks(history, rule, recent=False)
        assert law.shape == (232, len(names)) and law.dtype == np.float64
        selection_seed = seeds['selection_seed'] + evidence['ordinal']
        evaluation_seed = seeds['evaluation_seed'] + 100 * evidence['ordinal']
        starts_matrix = np.random.default_rng(selection_seed).integers(
            0, len(law), size=(allocation['selection_paths'], horizon // block),
        )
        selection_hash = GATE.ledger_hash(starts_matrix.tolist())
        assert selection_hash == decision['selection_draws_sha256']

        orders, baseline = [], {}
        cap_multiplier = 1 + D(settings['limit_band'])
        for security, quantity, limit in batch:
            quantity, mark, limit = D(quantity), D(str(quotes.at[security])), D(limit)
            assert quantity > 0 and quantity == int(quantity) and mark > 0
            assert limit == (mark * cap_multiplier).quantize(D('0.01'), rounding=ROUND_FLOOR)
            orders.append({'security_id': security, 'quantity': int(quantity), 'mark_usd': str(mark), 'limit_usd': str(limit)})
            lots = int(quantity) * 3 // 4
            if lots:
                baseline[security] = lots
        ids = [order['security_id'] for order in orders]
        assert len(ids) == len(set(ids)) == expected['order_count'] and set(ids).issubset(names)
        assert sum(order['quantity'] for order in orders) == expected['total_lots']
        assert len(baseline) == expected['baseline_names'] and sum(baseline.values()) == expected['baseline_lots']
        budget = sum(D(str(quotes.at[security])) * quantity for security, quantity in baseline.items())
        baseline_sha256 = sha256(json.dumps(baseline, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        assert budget == D(expected['budget']) and baseline_sha256 == expected['baseline_sha256']

        buffer = BytesIO()
        np.savez(buffer, block_returns=np.ascontiguousarray(law[:, [names.index(security) for security in ids]]))
        law_bytes = buffer.getvalue()
        data = {
            'signal': key, 'execution': str(execution), 'archive_sha256': ARCHIVE_SHA256,
            'settings_sha256': receipts[settings_path]['sha256'], 'calendar_sha256': receipts[CALENDAR]['sha256'],
            'law_sha256': sha256(law_bytes).hexdigest(), 'baseline_marked_budget_usd': str(budget),
            'baseline_positive_lots_sha256': baseline_sha256, 'capital_usd': str(nav), 'settled_cash_usd': str(cash),
            'fee_bps': fee, 'archive_selection_digest': selection_hash,
            'scenario': {'selection_seed': selection_seed, 'evaluation_seed_native': evaluation_seed,
                         'block_sessions': block, 'horizon_sessions': horizon, 'chunk_paths': plan['evaluation_chunk_paths']},
            'orders': orders,
            'evidence': {
                **evidence, 'archive': plan['archive'], 'archive_branch': plan['pvh_branch'], 'archive_method': plan['policy'],
                'selection_audit': audit, 'nav_components_usd': {field: str(value) for field, value in nav_components.items()},
                'archived_orders': len(orders), 'archived_lots': expected['total_lots'],
                'baseline_positive_names': len(baseline), 'baseline_lots': sum(baseline.values()), 'joint_block_count': len(law),
                'full_law_receipt': {'roster_sha256': GATE.ledger_hash(names), 'warmup_sha256': sha256(history.tobytes()).hexdigest(),
                                     'block_law_sha256': sha256(law.tobytes()).hexdigest(), 'draws_sha256': selection_hash},
                'source_receipts': [*receipts.values(), file_info(core.CONFIG)],
            },
        }
        name = expected['stem']
        artifacts[f'{name}.json'] = (json.dumps(data, indent=2, allow_nan=False) + '\n').encode()
        artifacts[f'{name}_law.npz'] = law_bytes
    return artifacts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true', help='Проверить побайтное совпадение четырех файлов')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        artifacts = build()
    for name, body in artifacts.items():
        target = args.output_dir / name
        if args.check:
            if target.read_bytes() != body:
                raise SystemExit(f'Содержимое изменилось: {target}')
        else:
            target.write_bytes(body)
        print(sha256(body).hexdigest(), target)


if __name__ == '__main__':
    main()
