"""Compare defensive sell-only trims after the incumbent risks exceed H43 budget."""

import argparse
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
FEE = D('.0003')
GRID = (D('.25'), D('.50'), D('.75'), D('1.00'))
LEVELS = (.0, .50, .75, 1.)
PROFILE = (.99, .10)


def book_info(book, signal, names, quote_map):
    decision = book['decisions'][signal]
    held = decision['signal_positions']
    assert held and held.keys() <= quote_map.keys()
    ids = sorted(held)
    quantities = np.array([int(D(held[k])) for k in ids])
    assert all(D(held[k]) == int(q) and q > 0 for k,q in zip(ids,quantities,strict=True))
    marks = [D(str(quote_map[k])) for k in ids]
    limits = [(mark * D('.95')).quantize(D('.01'),ROUND_CEILING) for mark in marks]
    assert all(0 < limit <= mark for limit,mark in zip(limits,marks,strict=True))
    archive = {k:(-D(q),D(p)) for k,q,p in dict(book['orders_common'])[signal] if D(q)<0}
    assert archive.keys() <= held.keys()
    for k,(q,p) in archive.items():
        i = ids.index(k)
        assert q == int(q) and q <= int(quantities[i]) and p == limits[i], (signal,k,q,p,limits[i])
    nav = D(decision['signal_nav_usd'])
    return {
        'ids': ids, 'quantity': quantities, 'marks': marks, 'limits': limits, 'opening_nav': nav,
        'columns': [names.index(k) for k in ids], 'original_sales': archive,
        'original_sales_lots': np.array([int(archive.get(k,(0,0))[0]) for k in ids]),
        'gross_cents_per_lot': np.array([int(100*value) for value in limits]),
    }


def terminal_terms(packet, returns):
    nav = packet['opening_nav']
    per_lot_mark = np.array([float(price/nav) for price in packet['marks']])
    one_sale_cost = np.array([float((mark - limit + FEE*limit)/nav)
                             for mark,limit in zip(packet['marks'],packet['limits'],strict=True)])
    assert (one_sale_cost>0).all()
    values = returns[:,packet['columns']]
    exposure = values * per_lot_mark
    held = -(exposure @ packet['quantity'])
    return held, exposure + one_sale_cost, exposure, one_sale_cost


def proportional(packet, ratio):
    limits,quantity = packet['gross_cents_per_lot'],packet['quantity']
    ideal = [D(int(q)) * ratio for q in quantity]
    rounded = np.array([int(x) for x in ideal])
    cap = int((ratio * D(int(limits @ quantity))).to_integral_value(ROUND_FLOOR))
    used = int(limits @ rounded)
    ranks = sorted(range(len(quantity)),key=lambda j:(int(ideal[j])-ideal[j],packet['ids'][j]))
    for idx in ranks:
        if rounded[idx] < quantity[idx] and used+limits[idx] <= cap:
            rounded[idx] += 1
            used += limits[idx]
    assert int(limits@rounded)==used<=cap and (rounded<=quantity).all()
    return rounded


def design_costs(held, marginal):
    n = len(held)
    tail_mass = (1-PROFILE[0])*n
    full = int(tail_mass)
    order = np.argsort(-held,kind='stable')
    return (marginal[order[:full]].sum(axis=0) + (tail_mass-full)*marginal[order[full]])/tail_mass


def targeted(packet, objective, control):
    price = packet['gross_cents_per_lot']
    target = int(price @ control)
    if not target:
        return np.zeros(len(control),dtype=int), {'solver':'zero_control','tolerance_usd':0.}
    tolerance = max(2500,target//100)
    constraint = LinearConstraint(price.astype(float),max(0,target-tolerance),target)
    scale = max(float(np.max(np.abs(objective))),1e-14)
    coefficient = objective/scale+1e-10*np.arange(len(objective))
    upper = packet['quantity']
    solution = milp(coefficient, integrality=np.ones(len(objective)),
                    bounds=Bounds(np.zeros(len(objective)),upper),constraints=constraint,
                    options={'time_limit':10.,'mip_rel_gap':1e-10})
    status = {'solver':solution.status,'tolerance_usd':tolerance/100}
    if not solution.success:
        return None,status
    lots = np.rint(solution.x).astype(int)
    assert np.max(abs(solution.x-lots))<=1e-5 and (lots>=0).all() and (lots<=upper).all()
    assert max(0,target-tolerance)<=price@lots<=target
    assert objective@lots <= objective@control + 1e-8
    return lots,status


def conditional_losses(held, per_lot, lot_counts, price, levels, knapsack):
    sale_amount = price * lot_counts
    marginal = per_lot * lot_counts
    full = held + marginal.sum(axis=1)
    total = int(sale_amount.sum())
    output = {}
    old = None
    for minimum in levels:
        if not minimum:
            loss = held + np.maximum(marginal,0).sum(axis=1)
            assert np.min(loss-held) >= -1e-13
        elif minimum == 1 or not total:
            loss = full
        else:
            not_sold = knapsack(-marginal, sale_amount, (1-minimum)*total)
            loss = full - (marginal*not_sold).sum(axis=1)
        if old is not None:
            assert np.max(loss-old)<=2e-13
        old = loss
        output[f'{minimum:.2f}'] = loss
    return output


def losses_for(packet,terms,lots,levels,ref,knapsack):
    held,marginal,exposure,cost=terms
    assessments = conditional_losses(held,marginal,lots,packet['gross_cents_per_lot'],levels,knapsack)
    if '1.00' in assessments:
        direct = -(exposure @ (packet['quantity'] - lots)) + cost @ lots
        np.testing.assert_allclose(assessments['1.00'],direct,atol=2e-13,rtol=0)
    return {key:ref.stats(loss,*PROFILE) for key,loss in assessments.items()}


def historical_fills(book, signal, packet):
    session = book['decisions'][signal]['after_trade']['execution_session']
    original = packet['original_sales']
    fills = {k:(-D(q),D(p)) for when,k,q,p,_ in book['fills_common'] if when == session and D(q)<0}
    assert fills.keys() <= original.keys()
    for key,(q,p) in fills.items():
        assert 0 < q <= original[key][0] and p >= original[key][1]
    return fills


def feasibility_receipt(packet,lots,fills=None):
    ids = packet['ids']
    subset = {k:int(q) for k,q in zip(ids,lots,strict=True) if q}
    original = packet['original_sales']
    def supported_by_origin(k,q):
        prior = fills.get(k,(0,0))
        if D(prior[1]) < packet['limits'][ids.index(k)]:
            return D(0)
        return min(D(q),D(prior[0]))
    gross = D(int(packet['gross_cents_per_lot']@lots))/100
    report = {'orders_whole_shares':subset, 'sale_limits_usd':{k:str(packet['limits'][ids.index(k)]) for k in subset},
              'gross_sales_at_limit_usd':str(gross),'estimated_fee_at_all_fills_usd':str(FEE*gross),
              'cash_proceeds_net_of_fee_after_settlement_if_all_fill_usd':str(gross*(1-FEE)),
              'new_sale_issues_not_in_original_packet':len(set(subset)-original.keys()),
              'limit_notional_shares_above_archived_sell_requests_usd':str(
                  sum(max(D(0),D(q)-D(original.get(k,(0,0))[0]))*packet['limits'][ids.index(k)]
                      for k,q in subset.items())),
              'largest_remaining_marked_stock_fraction_at_full_fill':float(
                  max((D(int(held-sold))*price for held,sold,price in zip(
                      packet['quantity'],lots,packet['marks'],strict=True)), default=D(0)) /
                  (packet['opening_nav']-sum((D(int(q))*(mark-limit+FEE*limit) for q,mark,limit in
                                             zip(lots,packet['marks'],packet['limits'],strict=True)),D(0))))}
    if fills is not None:
        overlap = sum(supported_by_origin(k,q)*packet['limits'][ids.index(k)] for k,q in subset.items())
        assert D(0)<=overlap<=gross
        report.update(historical_filled_quantity_overlap_at_compatible_limits_usd=str(overlap),
                      overlap_fraction_of_proposed_gross=float(overlap/gross) if gross else 0.,
                      historical_fill_overlap_is_not_replayed=True)
    return report


def choose(books,returns,ref,knapsack):
    terms=terminal_terms(books,returns)
    objective=design_costs(terms[0],terms[1])
    grid={}
    lock=None
    fallback=None
    for ratio in GRID:
        ctrl=proportional(books,ratio)
        lots,status=targeted(books,objective,ctrl)
        report={'solver':status,'proportional':feasibility_receipt(books,ctrl)}
        report['proportional_design_75']=losses_for(books,terms,ctrl,(.75,),ref,knapsack)['0.75']
        if lots is not None:
            result=losses_for(books,terms,lots,(.75,),ref,knapsack)['0.75']
            report['targeted']=feasibility_receipt(books,lots)
            report['targeted_design_75']=result
            fallback=(ratio,ctrl,lots)
            if result['passes'] and lock is None and np.any(lots):
                lock=ratio,ctrl,lots
        grid[str(ratio)]=report
    selected=lock or fallback
    assert selected is not None
    if not lock:
        assert selected[0]==GRID[-1], 'Full-capacity fallback failed its matching solver'
    return selected,lock is not None,grid


def tests(knapsack):
    rng=np.random.default_rng(460003)
    maximum=0.
    count=0
    for n in range(1,7):
        qty=rng.integers(1,5,size=n)
        price=rng.integers(2,7,size=n)
        gross=qty*price
        per_lot=rng.uniform(-.03,.03,size=(8,n))
        base=rng.uniform(-.05,.25,size=8)
        candidates=np.array(list(product((0.,1.),repeat=n)))
        observed=conditional_losses(base,per_lot,qty,price,LEVELS,knapsack)
        for threshold in LEVELS:
            cutoff=threshold*sum(gross)
            vertices=[candidates[candidates@gross>=cutoff]]
            for j in range(n):
                one_free=candidates[candidates[:,j]==0].copy()
                value=(cutoff-one_free@gross)/gross[j]
                admissible=(value>0)&(value<1)
                one_free[:,j]=value
                vertices.append(one_free[admissible])
            full=np.concatenate(vertices)
            a=per_lot*qty
            direct=base+(a@full.T).max(axis=1)
            settled=observed[f'{threshold:.2f}']
            np.testing.assert_allclose(settled,direct,atol=3e-13,rtol=0)
            for k in range(len(base)):
                lp=linprog(-a[k],A_ub=-gross[None,:],b_ub=[-cutoff],bounds=[(0,1)]*n,method='highs')
                assert lp.success and abs((base[k]-lp.fun)-settled[k]) <= 3e-13
            maximum=max(maximum,float(np.max(abs(direct-settled))))
            count+=len(base)
    return {'LP_and_complete_vertex_values_checked':count,'maximum_loss_error':maximum}


def run(args):
    # Import same nominal inputs and source history as H43.
    import importlib.util
    spec=importlib.util.spec_from_file_location('h43_reference',args.h43/'run.py')
    routing=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(routing)
    ref=routing.load_module(args.h32,'h32_scenario')
    cap=routing.load_module(args.h38,'h38_knapsack')
    h43=json.loads((args.h43/'result.json').read_text())
    targets={(row['signal'],row['method']):row for row in h43['packets']
             if row.get('validation',{}).get('first_uncertified_layer')=='held_only'}
    assert len(targets)==9
    archive,methods,signals,eligible,calendar,prices=ref.read_data(args.root,args.inputs)
    closing=prices.pivot(index='date',columns='ticker',values='adj_close')
    sources=prices.pivot(index='date',columns='ticker',values='source')
    locks=[]
    all_h43_seeds={s[k] for s in h43['seed_records'] for k in ('design_seed','validation_seed')}
    for index,signal in enumerate(signals):
        cohort=[method for method in ref.METHODS if (signal,method) in targets]
        if not cohort:
            continue
        day=pd.Timestamp(signal)
        window=calendar[calendar<=day][-253:]
        subset=eligible[eligible.signal_date.eq(day)&eligible.first_session.le(window[0])].sort_values('security_id')
        sample=closing.reindex(index=window,columns=subset.provider_ticker)
        vendor=sources.reindex(index=window,columns=subset.provider_ticker)
        subset=subset.loc[subset.provider_ticker.isin(sample.columns[sample.notna().all()&vendor.nunique().eq(1)])]
        assert len(subset)==archive['roster_by_signal'][signal]
        names=list(subset.security_id)
        quote_map=dict(zip(names,subset.close_nominal_candidate_usd,strict=True))
        loglaw=routing.log_law(sample[subset.provider_ticker].to_numpy())
        seeds=460001+100*index,460002+100*index
        assert not set(seeds)&all_h43_seeds
        design,design_hash=routing.sample(loglaw,seeds[0],2048)
        for method in cohort:
            packet=book_info(methods[method],signal,names,quote_map)
            choice,certified,detail=choose(packet,design,ref,cap.fill_knapsack)
            # Freeze quantity choices for every cohort member before starting the validation loop.
            locks.append((signal,method,packet,choice,certified,detail,seeds,design_hash,loglaw))
    reports=[]
    for signal,method,packet,choice,chosen,detail,seeds,design_hash,law in locks:
        validation,validation_hash=routing.sample(law,seeds[1],2048)
        assert design_hash!=validation_hash
        terms=terminal_terms(packet,validation)
        minimum,control,lots=choice
        orig=packet['original_sales_lots']
        fixtures={
            'archived_sell_only': losses_for(packet,terms,orig,LEVELS,ref,cap.fill_knapsack),
            'proportional': losses_for(packet,terms,control,LEVELS,ref,cap.fill_knapsack),
            'targeted': losses_for(packet,terms,lots,LEVELS,ref,cap.fill_knapsack),
        }
        no_fill=ref.stats(terms[0],*PROFILE)
        if not no_fill['passes']:
            assert all(not score['0.00']['passes'] for score in fixtures.values())
        realized=historical_fills(methods[method],signal,packet)
        old=targets[signal,method]['validation']['held_only']
        assert not old['passes']
        reports.append({'signal':signal,'method':method,'risk_members':len(packet['ids']),
                        'old_h43_no_fill':old,'new_no_fill':no_fill,'design_grid':detail,
                        'matches_size':str(minimum),'chosen_on_design':chosen,
                        'archived_sell_only':feasibility_receipt(packet,orig,realized),
                        'proportional':feasibility_receipt(packet,control,realized),
                        'targeted':feasibility_receipt(packet,lots,realized),
                        'validation':fixtures,
                        'paired_new_targeted_rescue_at_75': chosen and fixtures['targeted']['0.75']['passes']
                                                            and not fixtures['proportional']['0.75']['passes'],
                        'seed_receipts':{'design_seed':seeds[0],'validation_seed':seeds[1],
                                         'design_index_sha256':design_hash,'validation_index_sha256':validation_hash}})
    outcome={'cohort':len(reports),'old_h43_no_fill_failures':sum(not r['old_h43_no_fill']['passes'] for r in reports),
             'fresh_no_fill_failures':sum(not r['new_no_fill']['passes'] for r in reports),
             'selected_design_conditional_trims':sum(r['chosen_on_design'] for r in reports),
             'chosen_targeted_rescue_vs_matched_proportional':sum(r['paired_new_targeted_rescue_at_75'] for r in reports),
             'chosen_targeted_rescue_also_has_fresh_no_fill_failure':sum(
                 r['paired_new_targeted_rescue_at_75'] and not r['new_no_fill']['passes'] for r in reports),
             'conditional_targeted_pass_only_after_unaccepted_design_fallback':sum(
                 not r['chosen_on_design'] and r['validation']['targeted']['0.75']['passes'] for r in reports),
             'validation_passes':{arm:{level:sum(r['validation'][arm][level]['passes'] for r in reports)
                                       for level in ('0.00','0.50','0.75','1.00')}
                                  for arm in ('archived_sell_only','proportional','targeted')}}
    return {'study':'H46','summary':outcome,'inputs':h43['provenance'],
            'H43_result_sha256':sha256((args.h43/'result.json').read_bytes()).hexdigest(),
            'protocol_sha256':sha256((HERE/'protocol.json').read_bytes()).hexdigest(),
            'validation':tests(cap.fill_knapsack),'packets':reports}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=WORK/'archive_root')
    parser.add_argument('--inputs',type=Path,default=WORK/'hyp_risk/inputs')
    parser.add_argument('--h43',type=Path,default=WORK/'round3_routing')
    parser.add_argument('--h38',type=Path,default=WORK/'round3_risk/run.py')
    parser.add_argument('--h32',type=Path,default=WORK/'round2/risk/risk_h32.py')
    parser.add_argument('--output',type=Path,default=HERE/'result.json')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    with threadpool_limits(limits=1):
        report=run(args)
    payload=json.dumps(report,indent=2,allow_nan=False)+'\n'
    if args.check:
        assert args.output.read_text()==payload
    else:
        args.output.write_text(payload)
    print(json.dumps(report['summary'],indent=2))


if __name__=='__main__':
    main()
