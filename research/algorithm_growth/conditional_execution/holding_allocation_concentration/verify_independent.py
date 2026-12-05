"""Сверить точные объемы и пересчитать ES по упорядоченным предельным исполнениям"""
import hashlib
import json
import sys
from fractions import Fraction as F
from itertools import combinations
from math import comb
from pathlib import Path

import numpy as np


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def feasible_alternative(indices, positions, paid_per_dollar):
    """Исключить две переменные из ограничений на сумму и расходы"""
    for anchor, second, third in ((0, 1, 2), (1, 2, 0), (2, 0, 1)):
        names = [indices[k] for k in (anchor, second, third)]
        a, b, c = (paid_per_dollar[i] for i in names)
        if b == c:
            continue
        # Параметр есть приращение первой позиции в отмеченных долларах
        coeff = [F(1), (c-a)/(b-c), (a-b)/(b-c)]
        linear = sum(2*positions[i]*u for i,u in zip(names, coeff))
        quadratic = sum(u*u for u in coeff)
        if linear == 0:
            return None
        root = -linear/quadratic
        return {i: positions[i]+root*u for i,u in zip(names, coeff)}
    return None


def invariants(positions, paid_rates, quotes, limits, ceiling, names, fee, cash):
    total = sum(positions)
    square_sum = sum(v*v for v in positions)
    maximum = max(positions)
    gross = sum(v*limit/quote for v,limit,quote in zip(positions,limits,quotes))
    paid = sum(v*rate for v,rate in zip(positions,paid_rates))
    assert all(0<=v<=cap for v,cap in zip(positions,ceiling))
    assert paid==gross*(1+fee) and paid<=cash
    support = sorted(name for name,v in zip(names,positions) if v>0)
    return {
        'marked_usd':str(total), 'sum_squared_marked_usd':str(square_sum),
        'hhi_risky_sleeve':str(square_sum/(total*total)), 'largest_marked_usd':str(maximum),
        'max_weight_risky_sleeve':str(maximum/total),
        'max_weight_names':sorted(name for name,v in zip(names,positions) if v==maximum),
        'limit_notional_usd':str(gross), 'fee_usd':str(gross*fee),
        'full_execution_cash_usd':str(paid), 'full_execution_cost_vs_mark_usd':str(paid-total),
        'unspent_settled_cash_usd':str(cash-paid), 'positive_names':len(support),
        'covered_positive_names':len(support),
        'positive_names_sha256':hashlib.sha256(json.dumps(support,separators=(',',':')).encode()).hexdigest(),
    }, support


def empirical_risk(terminal, positions, paid_rates, capital):
    weights = np.array([float(v/capital) for v in positions if v>0])
    rates = np.array([float(v-1) for v,q in zip(paid_rates,positions) if q>0])
    returns = terminal[:,[i for i,v in enumerate(positions) if v>0]]
    transition = weights*rates
    assert (rates>0).all() and transition.sum()<1
    # Любой максимум является префиксом бумаг по отношению доходности к затратам
    ids = np.argsort(returns/rates,axis=1,kind='stable')
    numerator = np.take_along_axis(-returns*weights,ids,axis=1).cumsum(axis=1)
    paid = np.take_along_axis(np.broadcast_to(transition,returns.shape),ids,axis=1).cumsum(axis=1)
    ratios = numerator/(1-paid)
    maximum = np.maximum(ratios.max(axis=1),0)
    critical = np.maximum(-returns*weights+maximum[:,None]*transition,0).sum(axis=1)-maximum
    error = float(abs(critical).max())
    assert error < 2e-14
    worst = np.argsort(-maximum,kind='stable')
    # Верхний 1% этой эмпирической меры состоит из 40 полных путей и 0,96 следующего
    mass = F(len(maximum),100)
    whole = int(mass)
    cutoff_path = worst[whole]
    weighted_sum = maximum[worst[:whole]].sum()+float(mass-whole)*maximum[cutoff_path]
    return {
        'var99':float(maximum[cutoff_path]), 'weighted_tail_sum':float(weighted_sum),
        'tail_mass':str(mass), 'es99':float(weighted_sum/float(mass)),
        'maximum_ratio_equation_error':error, 'tail_boundary_path_zero_based':int(cutoff_path),
    }


def verify(stage):
    base = stage.parent/'holding_allocation_transfer'
    protocol = read(stage/'protocol.json')
    out = read(stage/'result.json')
    protocol_hash = '8df5e3ce7a7e554f1a3ce8980de752fc2b2cf414d960f4b79c719185e37f0a41'
    assert digest(stage/'protocol.json') == out['protocol_sha256'] == protocol_hash
    assert digest(stage/'result.json') == '57f16a04a37c14388543cca55821e79122e1a541a0bbc80a5662ce2b911a32d8'
    inputs = {filename:digest(base/filename) for filename in protocol['frozen_inputs_sha256']}
    assert inputs == protocol['frozen_inputs_sha256'] == out['input_sha256']
    info = read(base/'input.json')
    old_result = read(base/'result.json')
    plan = read(base/'protocol.json')
    rows = info['orders']
    names = [row['security_id'] for row in rows]
    marks = [F(row['mark_usd']) for row in rows]
    limits = [F(row['limit_usd']) for row in rows]
    fee = F(info['fee_bps'],10000)
    cash = F(info['settled_cash_usd'])
    capital = F(info['capital_usd'])
    rates = [(1+fee)*l/m for l,m in zip(limits,marks)]
    original = [row['quantity'] for row in rows]
    uniform = [3*q//4 for q in original]
    control_max = max(q*m for q,m in zip(uniform,marks))
    caps = [min(q,control_max//m)*m for q,m in zip(original,marks)]
    assert all(cap/mark==old_result['common_lot_caps'][name] for cap,mark,name in zip(caps,marks,names))
    selected = old_result['portfolio_orders']['sample_covariance']['lots']
    positions = [selected.get(name,0)*mark for name,mark in zip(names,marks)]
    eligible = sorted((i for i,w in enumerate(positions) if 0<w<max(positions)),key=names.__getitem__)
    assert len(eligible)==out['eligible_names'] and comb(len(eligible),3)==out['eligible_triples']
    failures = []
    for tri in combinations(eligible,3):
        reflection = feasible_alternative(tri,positions,rates)
        if reflection is None: failures.append('degenerate')
        elif not all(0<v<max(positions) for v in reflection.values()): failures.append('range')
        elif any(v>caps[i] for i,v in reflection.items()): failures.append('cap')
        else: break
    else: raise AssertionError('Нет допустимой тройки')
    assert failures == ['cap']*11 and len(failures)+1==out['examined_triples']
    assert [names[i] for i in tri]==[r['security_id'] for r in out['first_triple']]
    for i,row in zip(tri,out['first_triple']):
        assert (positions[i],reflection[i],rates[i]-1,caps[i],reflection[i]/marks[i])==tuple(
            F(row[k]) for k in ('marked_usd_before','marked_usd_after','relative_cost','cap_marked_usd','lots_after'))
    changed = [reflection.get(i,v) for i,v in enumerate(positions)]
    before,support = invariants(positions,rates,marks,limits,caps,names,fee,cash)
    after,changed_support = invariants(changed,rates,marks,limits,caps,names,fee,cash)
    assert support == changed_support and before==after==out['before']==out['after']
    law = np.load(base/'law.npz',allow_pickle=False)['block_returns']
    assert len(set(names)) == law.shape[1] == 236 and len(support)==210
    assert np.isfinite(law).all() and (law>-1).all() and set(support)<=set(names)
    settings = info['scenario']
    n = plan['evaluation_paths']
    chunk = settings['chunk_paths']
    count = settings['horizon_sessions']//settings['block_sessions']
    seed = settings['evaluation_seed_native']+plan['evaluation_seed_offset']
    assert (n,count,seed)==(4096,12,out['risk']['evaluation_seed'])
    chunks=[]
    native_hash=hashlib.sha256()
    for j,at in enumerate(range(0,n,chunk)):
        ix=np.random.Generator(np.random.PCG64(seed+j)).integers(0,len(law),(min(chunk,n-at),count))
        native_hash.update(np.expm1(np.log1p(law)[ix].sum(axis=1)).astype('<f8').tobytes())
        chunks.append((1+law)[ix].prod(axis=1)-1)
    assert native_hash.hexdigest()==out['risk']['evaluation_paths_sha256_f64_le']
    paths = np.concatenate(chunks)
    risk_before = empirical_risk(paths,positions,rates,capital)
    risk_after = empirical_risk(paths,changed,rates,capital)
    delta = risk_after['es99']-risk_before['es99']
    for actual,key in ((risk_before['es99'],'postfill_es99_before'),(risk_after['es99'],'postfill_es99_after'),(delta,'postfill_es99_delta_after_minus_before')):
        assert abs(actual-out['risk'][key])<2e-14
    assert abs(delta)>1e-12 and out['risk']['es99_differs']
    return {
        'result_sha256':digest(stage/'result.json'), 'evaluation_paths_sha256':native_hash.hexdigest(),
        'positive_names':len(support), 'eligible_names':len(eligible),
        'eligible_triples':comb(len(eligible),3), 'earlier_triples_over_cap':len(failures),
        'first_triple':[names[i] for i in tri], 'invariants':before,
        'limit_notional_minus_mark_usd':str(F(before['limit_notional_usd'])-F(before['marked_usd'])),
        'risk_before':risk_before, 'risk_after':risk_after, 'delta_es99_after_minus_before':delta,
    }


if __name__=='__main__':
    print(json.dumps(verify(Path(sys.argv[1])),indent=2))
