"""Chronological two-date market-block experiment for H26 (local licensed data)."""
from __future__ import annotations

import argparse
from decimal import Decimal as D, ROUND_FLOOR
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp

from run import HERE, drawdown_envelope, filehash, fixed_drawdown

WORK = HERE.parent
RAW = WORK / 'archive_root/.research_work/long_history'
PRICES = RAW / 'prices/johnbrick_prices.parquet'
FLAGS = RAW / 'universe/source/johnbrick_no_trade_days.csv'
INPUTS = HERE / 'inputs'
PLAN = HERE / 'market_protocol.json'


def whole_lot(kind, design, mark, buy_cost, maximum, uniform):
    n = len(mark)
    budget = float(uniform @ mark)
    loss = [np.maximum(0, buy_cost - x * mark) for x in design]
    bound = np.minimum(maximum, np.floor(2 * np.max(uniform * mark) / mark))
    assert np.all(uniform <= bound)
    width = n if kind == 'standalone' else n + 1
    rows = [np.r_[mark, np.zeros(width-n)], np.r_[mark + buy_cost, np.zeros(width-n)]]
    low = [budget * .999, -np.inf]
    high = [budget, float(uniform @ (mark + buy_cost)) + .0001]
    for block in design:
        mean = block.mean(axis=0) * mark - buy_cost
        rows.append(np.r_[mean, np.zeros(width-n)])
        low.append(float(uniform @ mean) - .0005)
        high.append(np.inf)
    if kind == 'minimax':
        for block in loss:
            for loss_vector in block:
                rows.append(np.r_[loss_vector, -1])
                low.append(-np.inf)
                high.append(0.)
        objective = np.r_[np.zeros(n), 1.]
    else:
        objective = np.mean([x.max(axis=0) for x in loss], axis=0)
    integrality = np.r_[np.ones(n), np.zeros(width-n)]
    ub = np.r_[bound, np.full(width-n, np.inf)]
    result = milp(objective, integrality=integrality, bounds=Bounds(0, ub),
                  constraints=LinearConstraint(rows, low, high),
                  options={'time_limit': 12, 'mip_rel_gap': .005})
    if result.x is None:
        return None, {'status': int(result.status), 'gap': None}
    chosen = np.rint(result.x[:n]).astype(int)
    assert np.abs(result.x[:n] - chosen).max() < 1e-5
    assert np.all((0 <= chosen) & (chosen <= bound))
    vector = np.r_[chosen, result.x[n:]]
    assert np.all(np.asarray(rows) @ vector <= np.array(high) + 1e-8)
    assert np.all(np.asarray(rows) @ vector >= np.array(low) - 1e-8)
    return chosen, {'status': int(result.status), 'gap': float(result.mip_gap)}


def quote_frame(ticks, dates):
    cols = ['date','ticker','close','adj_close','source']
    tape = pd.read_parquet(PRICES, columns=cols, filters=[
        ('date','>=',dates[0]),('date','<=',dates[-1]),('ticker','in',ticks),
    ])
    flags = pd.read_csv(FLAGS,usecols=['date','ticker'],parse_dates=['date']).drop_duplicates()
    tape = tape.merge(flags.assign(flagged=True), on=['date','ticker'],how='left',validate='one_to_one')
    mask = tape.flagged.isna() & tape.source.isin(('yahoo','tiingo','crsp','kaggle','wiki'))
    mask &= np.isfinite(tape.close) & (tape.close > 0) & np.isfinite(tape.adj_close) & (tape.adj_close > 0)
    tape = tape.loc[mask]
    return tuple(tape.pivot(index='date',columns='ticker',values=field).reindex(index=dates, columns=ticks)
                 for field in ('adj_close','source'))


def market_drawdown(values, exposure, costs, use_forward):
    histories = np.stack([values[i:i+22] / values[i]-1 for i in range(0, 252, 21)])
    if use_forward:
        histories = np.r_[histories, (values[252:]/values[252]-1)[None, :, :]]
    cash_draw = np.zeros((len(histories), 1, len(exposure)))
    slopes = np.concatenate((cash_draw, histories * exposure - costs), axis=1)
    design, masks = drawdown_envelope(slopes[:8])
    witness = masks[int(design.argmax())]
    futures = slopes[8:]
    dd, _ = drawdown_envelope(futures)
    full = fixed_drawdown(futures, np.ones(len(exposure)))
    witness_dd = fixed_drawdown(futures, witness)
    assert np.all(dd + 1e-10 >= full) and np.all(dd + 1e-10 >= witness_dd)
    terminal = np.maximum(-futures[:, -1], 0.).sum(axis=1)
    passed = (terminal <= .10) & (dd > .15)
    return {'held_out_envelope':dd.tolist(), 'held_out_groups':full.tolist(),
            'held_out_fixed_design_witness': witness_dd.tolist(),
            'held_out_terminal_envelope':terminal.tolist(),
            'terminal_pass_drawdown_fail':int(passed.sum()),
            'max_envelope_minus_groups':float(np.max(dd-full)), 'forward_included':use_forward}


def anchor(day, orders_file, method, calendar, drawdown=False):
    archive = WORK / 'evidence' / orders_file
    original = json.load(gzip.open(archive))
    states = original['methods'] if orders_file.startswith('holding') else original['pvh_cases']['2020-03-19']['methods']
    ref = states[method]
    signal, orders = ref['orders_common'][0]
    assert signal == day
    assert all(D(x[1]) > 0 for x in orders)
    capital = D(ref['decisions'][signal]['signal_nav_usd'])
    index = calendar.index.get_loc(pd.Timestamp(signal))
    dates = calendar.index[index-252:index+22]
    assert len(dates) == 274
    admission = pd.read_parquet(INPUTS/'admissions.parquet', filters=[('signal_date','=',pd.Timestamp(day))])
    window = pd.read_parquet(INPUTS/'windows.parquet', filters=[('signal_date','=',pd.Timestamp(day))])
    nominal = pd.read_parquet(INPUTS/'marks.parquet', filters=[('signal_date','=',pd.Timestamp(day))])
    bridge = admission.merge(window,on=['signal_date','security_id','provider_ticker'],validate='one_to_one')
    bridge = bridge.merge(nominal, on=['signal_date','security_id'], suffixes=('','_nominal'),
                          validate='one_to_one').set_index('security_id')
    bridge = bridge[bridge.nominal_mark_admitted & (bridge.first_session <= dates[0])]
    for x in ('membership_available_at_utc','ticker_known_at_utc','cusip_known_at_utc','latest_anchor_published_at_utc'):
        bridge = bridge[pd.to_datetime(bridge[x],utc=True,format='mixed') <= pd.to_datetime(bridge.signal_at_utc,utc=True,format='mixed')]
    decision_time = pd.to_datetime(bridge.signal_at_utc, utc=True, format='mixed').min()
    assert (pd.to_datetime(calendar.loc[dates[:253],'daily_bar_available_at_utc'], utc=True,format='mixed') <= decision_time).all()
    active = [row for row in orders if row[0] in bridge.index]
    ids = [row[0] for row in active]
    ticks = bridge.loc[ids,'provider_ticker'].tolist()
    assert len(set(ticks)) == len(ticks)
    mark = [D(str(x)) for x in bridge.loc[ids,'close_nominal_candidate_usd']]
    limits = [D(x[2]) for x in active]
    assert all((p*D('1.05')).quantize(D('.01'),rounding=ROUND_FLOOR) == l
               for p,l in zip(mark,limits,strict=True))
    price, source = quote_frame(ticks,dates)
    history = price.iloc[:253]
    selection = (history.notna().all() & (source.iloc[:253].nunique() == 1)).to_numpy()
    chosen_ids = list(np.array(ids)[selection])
    m = np.array([float(p/capital) for p in mark])[selection]
    fee = np.array([float((l*D('1.0003')-p)/capital) for p,l in zip(mark,limits,strict=True)])[selection]
    maximum = np.array([int(D(x[1])) for x in active])[selection]
    values = price.to_numpy()[:,selection]
    gross_block = values[21:253:21] / values[:232:21] - 1.
    assert len(gross_block) == 12
    design = [gross_block[:4], gross_block[4:8]]
    uniform = np.floor(maximum * .75).astype(int)
    allocations, runs = {'uniform':uniform}, {}
    for name in ('standalone','minimax'):
        v, receipt = whole_lot(name, design, m, fee, maximum, uniform)
        runs[name] = receipt
        if v is not None:
            allocations[name] = v
    next_date = pd.Timestamp(next(x for x in ref['decisions'] if x > signal))
    next_admitted = pd.read_parquet(INPUTS/'admissions.parquet',filters=[('signal_date','=',next_date)])
    next_pairs = set(zip(next_admitted.security_id,next_admitted.provider_ticker,strict=True))
    matching = np.array([(s,t) in next_pairs for s,t in zip(chosen_ids,np.array(ticks)[selection],strict=True)])
    used = np.any(np.array(list(allocations.values())) > 0,axis=0)
    available = (np.isfinite(values[253:]).all(axis=0)
                 & (source.iloc[252:].nunique().to_numpy()[selection] == 1) & matching)
    actual = (values[-1] / values[252] - 1.) if np.all(available[used]) else None
    report = {}
    for name, w in allocations.items():
        exposure = m * w
        ending = gross_block[8:] * exposure - fee * w
        losses = np.maximum(0., -ending).sum(axis=1)
        result = {'marked_NAV_fraction': float(exposure.sum()),
                  'spend_NAV_fraction': float((exposure+fee*w).sum()), 'orders': int((w>0).sum()),
                  'HHI':float(((exposure/exposure.sum())**2).sum()),
                  'max_holdout_loss':float(losses.max()), 'mean_holdout_loss':float(losses.mean()),
                  'holdout_any_fill_losses': losses.tolist(), 'holdout_full_fill_net_returns': ending.sum(axis=1).tolist(),
                  'next_block':None}
        if actual is not None:
            gain = (actual[used]*exposure[used]-fee[used]*w[used])
            result['next_block'] = {'full_fill_net_return':float(gain.sum()),
                                    'any_fill_loss':float(np.maximum(0.,-gain).sum())}
        if drawdown:
            quotes = values[:,used] if actual is not None else values[:253,used]
            result['drawdown'] = market_drawdown(quotes, exposure[used], (fee * w)[used], actual is not None)
        report[name] = result
    return {'date':day,'source_closed_order_count':len(orders),'exact_bridge_count':len(active),
            'fit_cohort_count':len(chosen_ids),'shared_realized_outcome_support':int((used&available).sum()),
            'shared_outcome_required':int(used.sum()), 'next_endpoint':str(dates[-1].date()),
            'pre_signal_holdout_endpoints':[str(dates[i].date()) for i in (189,210,231,252)],
            'solver':runs,'methods':report,'book_sha256':filehash(archive)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--drawdown', action='store_true')
    args = parser.parse_args()
    protocol = json.loads(PLAN.read_text())
    calendar = pd.read_csv(INPUTS/'calendar.csv',parse_dates=['date']).set_index('date')
    receipt = {path.name: filehash(path) for path in (PRICES,FLAGS,INPUTS/'calendar.csv',
                INPUTS/'admissions.parquet',INPUTS/'windows.parquet',INPUTS/'marks.parquet')}
    data = {'protocol_sha256':filehash(PLAN),'code_sha256':filehash(Path(__file__)),
            'input_receipts':receipt,'anchors':[anchor(*case,calendar,args.drawdown) for case in protocol['anchors']]}
    path = HERE / ('market_drawdown_result.json' if args.drawdown else 'market_result.json')
    if args.drawdown:
        data['drawdown_protocol_sha256'] = filehash(HERE/'market_drawdown_protocol.json')
    if args.check:
        assert data == json.loads(path.read_text())
    else:
        path.write_text(json.dumps(data,indent=2)+'\n')
    for item in data['anchors']:
        print(item['date'],item['fit_cohort_count'],item['shared_realized_outcome_support'],item['shared_outcome_required'],
              [(k,v['max_holdout_loss'],v['next_block']) for k,v in item['methods'].items()],flush=True)


if __name__ == '__main__':
    main()
