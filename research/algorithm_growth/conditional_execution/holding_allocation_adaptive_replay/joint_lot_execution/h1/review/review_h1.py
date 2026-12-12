"""Cross-check H1 against a half-roster join and literal common cancellation."""
from random import Random

from oracle import D, FEE, SCALES, atoms, fsum, full_oracle, np, rows_for_mask
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.h1 import study
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.selection import Buy


def close(got,wanted):
    return abs(got-wanted) <= 1e-12


def main():
    rng = Random(3112026)
    max_score_error = 0.
    max_cross_error = 0.
    counts = dict(cases=0, alternatives=0, changing_cases=0, masks=0, two_or_more_buckets=0)
    for k in range(500):
        n = rng.randrange(4,9)
        cents = [rng.choice([1000,1020,1040,1060]) for _ in range(n)]
        limits = [D(rng.choice([11,12,13])) for i in range(n)]
        groups = [int(i >= n//2) for i in range(n)]
        caps = [rng.randrange(1,4) for _ in range(n)]
        standard = tuple(rng.randrange(i+1) for i in caps)
        cash = D(100000)
        if sum(standard) == 0:
            continue
        matrix = np.asarray([[rng.gauss(0,1) for _ in range(n)] for _ in range(5)])
        cov = np.cov(matrix,rowvar=False,ddof=1)
        per = []
        for i in range(n):
            firsts = [rng.choice([10.,11.,12.,13.]) for u in range(4)]
            lasts = [rng.uniform(8,15) for u in range(4)]
            total = fsum(firsts)/4
            filled = fsum(x for x in firsts if x<=limits[i])/4
            forced = fsum(y-x*float(1+FEE) for x,y in zip(firsts,lasts,strict=True))/4
            joint = fsum(y-x*float(1+FEE) for x,y in zip(firsts,lasts,strict=True) if x<=limits[i])/4
            per.append(dict(p=sum(x<=limits[i] for x in firsts)/4,a=total,b=filled,F=forced,H=filled*forced/total,J=joint))
        expected, controls, winners, count = full_oracle(cents,limits,groups,caps,standard,cash,cov,per)
        buys = [Buy(f'{i:02d}',p,l,g,cap,q) for i,(p,l,g,cap,q) in enumerate(zip(cents,limits,groups,caps,standard,strict=True))]
        moments = study.moments(*[[a[tag] for a in per] for tag in ('p','a','b','F','J')])
        actual = []
        result = study.search(buys,cash,cov,moments,actual.append)
        assert count == (result['enumerated_vectors'],result['cash_rejected'],result['variance_eligible'])
        assert len(controls) == result['paired_buckets']
        vectors = [(total,reserve,lots) for (total,reserve),rows in expected.items() for lots in rows]
        assert [(row['total_cents'],row['reserve_usd'],row['lots']) for row in actual] == sorted(vectors)
        counts['two_or_more_buckets'] += len(controls)>1
        for row in actual:
            q,m = row['lots'],row['matched_lots']
            assert m == controls[row['total_cents'],row['reserve_usd']]
            if q==m:
                assert row['status']=='nearest_control'
                continue
            assert (row['variance'] < row['matched_variance']-1e-15)==(row['status']=='variance_eligible')
            if row['status']=='variance_eligible':
                counts['alternatives'] += 1
                for rule in SCALES:
                    independent_score, mask, scores, terms = rows_for_mask(q,m,per,rule)
                    actual_score=row['scores'][rule]
                    assert close(actual_score['minimum_score'],independent_score)
                    assert actual_score['worst_mask_index']==(0 if mask is None else mask+1)
                    assert all(close(c,t) for c,t in zip(actual_score['contribution_by_id'],terms,strict=True))
                    assert all(close(c,t) for c,t in zip(actual_score['score_by_mask'],scores.values(),strict=True))
                    counts['masks'] += len(scores)
                    max_score_error=max(max_score_error,abs(actual_score['minimum_score']-independent_score))
                for kind,meaning in (('forced','a'),('limited','b')):
                    for key,lots in (('purchases_by_mask',q),('matched_purchases_by_mask',m)):
                        for index in range(n+1):
                            independently_summed = fsum(q*atom[meaning] for i,(q,atom) in enumerate(zip(lots,per),1) if i!=index)
                            assert close(row[key][kind][index],independently_summed)
        for rule in SCALES:
            row=result['winners'][rule]
            q,m,score,total,reserve=winners[rule]
            assert (row['lots'],row['matched_lots'],row['total_cents'],row['reserve_usd']) == (q,m,total,reserve)
            assert close(row['scores'][rule]['minimum_score'],score)
        pairs=result['pairs']
        for left,right in (('F','H'),('H','J'),('F','J')):
            old,new=winners[left],winners[right]
            q,w=old[0],new[0]
            m,u=old[1],new[1]
            differences=[a-b for a,b in zip(w,q,strict=True)]
            pair=pairs[f'{left}-{right}']
            assert (pair['different_order'],pair['l1_lots'],pair['changed_names']) == (
                any(differences),sum(map(abs,differences)),sum(bool(d) for d in differences))
            ow,old_mask,old_scores,_=rows_for_mask(q,m,per,left)
            ov,_,new_scores,_=rows_for_mask(q,m,per,right)
            nv,*_=rows_for_mask(w,u,per,right)
            independently=(new_scores[old_mask]-old_scores[old_mask],new_scores[old_mask]-ov,nv-ov,nv-ow)
            for key,expected_value in zip(('on_old_package_and_mask_usd','mask_gap_subtracted_usd','reselection_usd','change_usd'),independently,strict=True):
                assert close(pair[key],expected_value)
                max_cross_error=max(max_cross_error,abs(pair[key]-expected_value))
        counts['changing_cases']+=len(set(winners[rule][0] for rule in SCALES))>1
        counts['cases']+=1

    rng=np.random.default_rng(774)
    max_p34_error=0.
    for k in range(75):
        n=7
        rows=int(rng.integers(2,120))
        prices=np.exp(np.cumsum(rng.normal(0,.01,size=(rows+21,n)),axis=0))
        law=np.exp(rng.normal(0,.06,size=(rows,n)))-1
        marks=[D(int(k))/100 for k in rng.integers(100,30000,size=n)]
        limits=[(d * D('.99')).quantize(D('.01')) for d in marks]
        expected=atoms(prices,law,marks,limits)
        buys=[Buy(f'{i:02d}',int(round(p*100)),l,int(i>=n//2),1,1) for i,(p,l) in enumerate(zip(marks,limits,strict=True))]
        actual,_=study.forecast(prices,law,buys)
        for i,atom in enumerate(expected):
            assert close(actual.probability[i],atom['p'])
            for label in ('a','b','F','H','J'):
                error=abs(atom[label]-getattr(actual,label)[i])
                assert error <= 1e-12
                max_p34_error=max(max_p34_error,error)
    print({**counts,'max_score_error_USD':max_score_error,'max_decomposition_error_USD':max_cross_error,
           'P34_windows':75,'P34_name_windows':525,'max_P34_error_USD':max_p34_error})


if __name__ == '__main__':
    main()
