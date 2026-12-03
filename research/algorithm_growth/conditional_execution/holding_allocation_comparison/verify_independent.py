"""Независимая сверка лотов, риска удержания и эффекта полного исполнения"""

import argparse
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits
from tools.s09 import partial_fill_envelope as source


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def comparison(stage):
    protocol_file, result_file = stage/'protocol.json', stage/'result.json'
    p, result = [json.loads(path.read_bytes()) for path in (protocol_file, result_file)]
    assert digest(protocol_file) == result['protocol_sha256'] == '7e83aff55cb259f310502678f556862ce2f67e131c9e81bb3fd4ad96bc98ee27'
    plan=json.loads(source.CONFIG.read_bytes())['archived_case']
    cfg=json.loads(source.gate.replay.PROTOCOL.read_bytes())
    settings,rule=[json.loads((source.ROOT/cfg[k]).read_bytes()) for k in ('s04_protocol','s06_protocol')]
    archive,_,account,original,marks_by_id,names,law=source.read_batch(plan,settings,rule)
    assert len(names)==268 and len(original)==249 and digest(archive)==p['source_archive_sha256']
    nav=D(account['signal_nav_usd']); cash=D(account['settled_cash_on_signal_usd']); assert nav==cash==100000
    ids=[k for k,_,_ in original]; marks=[D(str(marks_by_id[k])) for k in ids]
    caps=[int(D(str(q))) for _,q,_ in original]; limits=[D(str(l)) for _,_,l in original]
    uniform=[qty*3//4 for qty in caps]; target=D(p['marked_budget_usd']); fee=D('.0003')
    assert sum(q*m for q,m in zip(uniform,marks))==target
    max_name=max(q*m for q,m in zip(uniform,marks)); cap=np.array([min(q,int(max_name//m)) for q,m in zip(caps,marks)])
    assert dict(zip(ids,cap))==result['common_lot_caps']
    active=law[:,[names.index(k) for k in ids]]; assert active.shape==(232,249)
    center=active-active.mean(axis=0); covariance=center.T@center/(len(active)-1)
    seed=result['evaluation_seed']; assert seed==1021169
    # Те же индексы синхронных блоков. Терминальную цену получаем произведением множителей
    gains=[]
    for i in range(16):
        indices=np.random.default_rng(seed+i).integers(0,len(active),size=(256,12))
        gains.append(np.prod((1+active)[indices],axis=1))
    gross=np.concatenate(gains)
    out={}; logs={}
    for name,row in result['candidate_orders'].items():
        orders={k:(int(q),D(str(l))) for k,q,l in row['orders']}; assert len(orders)==len(row['orders'])
        assert all(q>0 and l==limits[ids.index(k)] for k,(q,l) in orders.items())
        lots=[orders.get(k,(0,0))[0] for k in ids]; assert np.all(lots<=cap)
        spent=sum(q*l for q,l in zip(lots,limits)); marked=sum(q*m for q,m in zip(lots,marks)); expense=spent*(1+fee)
        assert 0<=target-marked<=target*D(str(p['relative_marked_budget_tolerance'])) and expense<=cash
        assert marked==D(row['marked_notional_usd']) and spent*fee==D(row['purchase_fee_usd']) and expense==D(row['required_cash_usd'])
        if name=='uniform': assert lots==uniform
        weights=np.array([float(q*m/nav) for q,m in zip(lots,marks)])
        pay=np.array([float(q*l*(1+fee)/nav) for q,l in zip(lots,limits)])
        at_close=weights-pay; at_end=gross*weights-pay
        assert 1+np.minimum(at_close,0).sum()>0
        logs[name]=np.log(1+at_end.sum(axis=1))
        # Оптимальное исполнение при текущем отношении из денежного тождества NAV
        worst=np.zeros(len(gross))
        for step in range(20):
            fill=(1-worst[:,None])*at_close>at_end
            ratio=1-(1+(fill*at_end).sum(axis=1))/(1+(fill*at_close).sum(axis=1))
            if np.max(np.abs(worst-ratio))<1e-14: break
            worst=ratio
        else: raise AssertionError('Нет сходимости отношения')
        desc=np.sort(ratio)[::-1]; var=desc[40]; es=(desc[:40].sum()+.96*desc[40])/40.96
        count=int((ratio>.1).sum()); frac=np.asarray(weights)/weights.sum(); hhi=float(frac@frac)
        ref=result['evaluation'][name]; assert abs(var-ref['envelope_post']['var'])<1e-12 and abs(es-ref['envelope_post']['es'])<1e-12
        assert count==ref['envelope_post']['paths_strictly_above_budget'] and abs(hhi-ref['risky_sleeve_hhi'])<1e-12
        item={'issues':len(orders),'shares':sum(lots),'marked_usd':str(marked),'required_cash_usd':str(expense),'commission_usd':str(spent*fee),'es99_post':float(es),'var99_post':float(var),'over_10pct':count,'risky_sleeve_hhi':hhi}
        if name!='uniform':
            m=covariance if name=='sample_covariance' else (.5*covariance+.5*np.diag(np.diag(covariance)))
            shares=np.array(result['optimization'][name]['continuous_shares']); cweights=shares*np.array(marks,float)/float(target)
            assert abs(cweights.sum()-1)<1e-10 and np.all(shares>=-1e-10) and np.all(shares<=cap+1e-10)
            capw=cap*np.array(marks,float)/float(target); g=m@cweights; left=1.; minimum=0.
            for i in np.argsort(g,kind='stable'):
                x=min(left,capw[i]);minimum+=x*g[i];left-=x
                if left<=0:break
            gap=float(cweights@g-minimum); assert abs(gap)<=result['optimization'][name]['first_order_gap_tolerance']
            item['continuous_first_order_gap']=gap
        out[name]=item
    contrasts={}
    candidate='shrunk_covariance'
    for comparator in ('uniform','sample_covariance'):
        effect=float((logs[candidate]-logs[comparator]).mean()); es_gain=out[comparator]['es99_post']-out[candidate]['es99_post']
        ref=result['paired_contrasts'][comparator]
        assert abs(effect-ref['paired_expected_log_delta'])<1e-12 and abs(es_gain-ref['es99_reduction'])<1e-12
        assert D(out[comparator]['marked_usd'])==D(out[candidate]['marked_usd'])==target
        assert abs(effect-ref['paired_expected_log_delta_normalized'])<1e-12 and abs(es_gain-ref['es99_reduction_normalized'])<1e-12
        contrasts[comparator]={'mean_paired_log_return':effect,'es_reduction':es_gain,'pass':bool(effect>=0 and es_gain>0)}
    admitted=out[candidate]['over_10pct']<=40 and all(c['pass'] for c in contrasts.values())
    assert admitted==result['risk_comparison_admitted']
    return {'protocol_sha256':digest(protocol_file),'result_sha256':digest(result_file),'evaluation_seed':seed,'evaluation_paths':len(gross),'portfolios':out,'contrasts':contrasts,'admitted':admitted}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('stage',type=Path);args=parser.parse_args()
    with threadpool_limits(limits=1): print(json.dumps(comparison(args.stage),ensure_ascii=False,indent=2,allow_nan=False))
