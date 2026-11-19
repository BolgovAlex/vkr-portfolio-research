"""Compare APH carried valuation with separately admitted conditional sales."""

from datetime import date
from decimal import Decimal, ROUND_CEILING, localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation import s04_r4_aph as aph
from tools.data_foundation import s04_replay_continuity as r2
from tools.data_foundation import s04_replay_r3 as r3
from tools.stage_close.s03 import file_info, load_json, save_json


EXIT_FINRA = r2.EXECUTIONS.with_name('exit_finra_evidence.csv')
EXIT_HALT = r2.EXECUTIONS.with_name('exit_halt_evidence.csv')
OUT = aph.OUT / 'exit_sensitivity_replay.json'
SIGNALS = {
    date(2021, 4, 1): date(2021, 3, 31),
    date(2021, 5, 3): date(2021, 4, 30),
    date(2021, 6, 1): date(2021, 5, 28),
}
START = date(2020, 12, 31)
POLICY = 'equal_weight_30_identifier'


def verified_exits(inputs, plan):
    marks, actions, decisions, _, _, _, halts, trade_keys, _, _ = inputs
    _, expected, _ = aph.build_overlay()
    matches = {date.fromisoformat(row['date']): row for row in aph.verify_cta(expected)}
    references = pd.read_csv(r2.EXECUTIONS, index_col=r2.KEY)
    finra = pd.read_csv(EXIT_FINRA)
    finra = finra.loc[finra.security_id.eq(aph.SECURITY)].set_index(r2.KEY, verify_integrity=True)
    halt_evidence = pd.read_csv(EXIT_HALT, index_col=r2.KEY)
    results = []
    for sell_day, signal_day in SIGNALS.items():
        archived_key = str(sell_day), aph.SECURITY
        key = sell_day, aph.SECURITY
        old = references.loc[archived_key]
        mark = marks.loc[(pd.Timestamp(sell_day), aph.SECURITY)]
        assert old.source_symbol == aph.SYMBOL and old.identity_for_exit
        assert old.positive_regular_session_volume and old.positive_finra_sources == 1
        assert not old.blocks_close and not old.sell_reference_supported and pd.isna(old[aph.NOMINAL])
        assert key not in trade_keys and key not in halts and archived_key not in halt_evidence.index
        assert aph.SECURITY not in actions.get(sell_day, {})
        assert not mark.basis_failure and not mark.cash_failure and mark.share_factor_from_anchor == 2
        assert not decisions[signal_day].security_id.eq(aph.SECURITY).any()
        assert pd.Timestamp(sell_day) == decisions[signal_day].next_scheduled_session.unique()[0]
        reported = finra.loc[archived_key]
        assert reported.source == 'finra_cnms' and reported.source_symbol == aph.SYMBOL
        assert reported.total_volume > 0 and reported.url.startswith('https://cdn.finra.org/')
        cta = matches[sell_day]
        assert cta['nominal_close_usd'] == mark[aph.NOMINAL]
        quote_at_signal = marks.at[(pd.Timestamp(signal_day), aph.SECURITY), aph.NOMINAL]
        limit = (Decimal(str(quote_at_signal)) * (1 - Decimal(plan['limit_band']))).quantize(
            Decimal('0.01'), rounding=ROUND_CEILING)
        assert Decimal(str(cta['nominal_close_usd'])) >= limit
        results.append({**cta, 'signal_date': str(signal_day), 'sale_limit_usd': str(limit),
                        'finra_total_volume': int(reported.total_volume), 'finra_url': reported.url,
                        'finra_sha256': reported.source_sha256})
    return results


def main():
    baseline_file = r3.OUT / 'replay.json'
    baseline = load_json(baseline_file)
    plan = load_json(replay.PROTOCOL)
    marks, actions, decisions, clocks, releases, tape, halts, trade_keys, universe, files = replay.load_inputs(False)
    marks, _ = r2.extend_positions(marks, actions, tape, halts, trade_keys)
    r2.restore_splits(marks, actions)
    r3.apply_cash(actions, r3.BASE_CASH, previous=True)
    assert r3.apply_cash(actions, r3.FULL_CASH) == baseline['new_cash']
    assert r3.apply_marks(marks, trade_keys, decisions) == baseline['new_marks']
    aph.apply_aph(marks, actions)
    base = marks, actions, decisions, clocks, releases, tape, halts, trade_keys, universe, files
    evidence = verified_exits(base, plan)
    exits = {(date.fromisoformat(row['date']), aph.SECURITY) for row in evidence}
    alternative = base[:7] + (trade_keys | exits,) + base[8:]
    assert trade_keys.isdisjoint(exits)
    rows = []
    with localcontext() as context:
        context.prec = 40
        for fee in plan['fee_bps']:
            kwargs = {'start': START, 'policy': POLICY, 'bps': fee}
            old, old_orders, old_fills, old_daily = replay.replay(plan, base, **kwargs)
            new, new_orders, fills, daily = replay.replay(plan, alternative, **kwargs)
            applied = [(day, issue, size, price, cost) for day, issue, size, price, cost in fills
                       if (day, issue) in exits]
            assert len(applied) == 1 and applied[0][2] < 0
            day, _, quantity, price, fee_usd = applied[0]
            reference, = [row for row in evidence if row['date'] == str(day)]
            assert price == Decimal(str(reference['nominal_close_usd']))
            scheduled, = [orders for signal_day, _, orders in new_orders if signal_day == SIGNALS[day]]
            assert (aph.SECURITY, quantity, Decimal(reference['sale_limit_usd'])) in scheduled
            for before, after in ((old_orders, new_orders), (old_fills, fills), (old_daily, daily)):
                assert [row for row in before if row[0] < day] == [row for row in after if row[0] < day]
            assert old['unknown']['key'] == aph.SECURITY and old['unknown']['day'] == '2021-06-02'
            assert new['last_completed_session'] > old['last_completed_session']
            rows.append({'carried_marks_control': old, 'conditional_sale_sensitivity': new,
                         'sale': {**reference, 'shares': int(-quantity), 'fee_usd': str(fee_usd)}})
            print(f"APH exit: {fee} bps, sale {day}, path through {new['last_completed_session']}", flush=True)
    sources = {*files, baseline_file, replay.PROTOCOL, r3.BASE_CASH, r3.FULL_CASH, r3.NEW_MARKS, r2.EVENTS,
               r2.SPLITS, r2.MARKS, r2.EXECUTIONS, EXIT_FINRA, EXIT_HALT, aph.OVERLAY, aph.OUT / 'verification.json'}
    save_json(OUT, {'run_id': 's04-r4-aph-exit-sensitivity', 'buy_admissions_added': 0, 'sale_references': evidence,
                    'start': str(START), 'policy': POLICY, 'paired_runs': rows,
                    'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
                    'inputs': [file_info(path) for path in sorted(sources)],
                    'code': [file_info(Path(path)) for path in (__file__, replay.__file__, aph.__file__)]})


if __name__ == '__main__':
    main()
