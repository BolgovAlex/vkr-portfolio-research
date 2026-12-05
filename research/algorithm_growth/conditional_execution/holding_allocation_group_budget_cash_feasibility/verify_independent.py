"""Проверить лоты и резерв P14 точным подсчетом целых ограниченных решений"""
from argparse import ArgumentParser
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path

def hashed_bytes(path):
    return sha256(path.read_bytes()).hexdigest()

def canonical(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def coefficients(prices, caps, target):
    """Коэффициенты произведения (1 + x^m + ... + x^(mq)) для всех суффиксов"""
    suffix = [[1] + [0] * target]
    for price, cap in zip(reversed(prices), reversed(caps)):
        old = suffix[-1]
        row = old.copy()
        removal = (cap + 1) * price
        for n in range(price, target + 1):
            row[n] += row[n-price]
            if n >= removal:
                row[n] -= old[n-removal]
        suffix.append(row)
    return list(reversed(suffix))

def rank(vec, prices, suffix, target):
    result = 0
    left = target
    for i,(qty,price) in enumerate(zip(vec,prices)):
        result += sum(suffix[i+1][left-v*price] for v in range(qty))
        left -= qty*price
    assert left == 0
    return result

def vector(number, prices, caps, suffix, target):
    result = []
    for i,(price,cap) in enumerate(zip(prices,caps)):
        for v in range(min(cap,target//price)+1):
            count = suffix[i+1][target-v*price]
            if count > number:
                result.append(v)
                target -= v*price
                break
            number -= count
        else:
            raise AssertionError('Позиция в перечне решений не найдена')
    assert not(target or number)
    return result

def cash(rows, lots, receipt, actual, fee):
    pos = {r['security_id']:v for r,v in zip(rows,lots) if v}
    mark = sum(v*F(r['signal_mark_usd']) for r,v in zip(rows,lots))
    limit = sum(v*F(r['limit_usd']) for r,v in zip(rows,lots))
    total = limit*(1+fee)
    assert (mark,limit,limit*fee,total,actual-total) == tuple(F(receipt[k]) for k in (
        'marked_usd','limit_notional_usd','fee_usd','reserved_usd','remaining_settled_cash_usd'))
    assert receipt['positive_lots'] == pos and receipt['positive_lots_sha256'] == canonical(pos)
    return total

def run(stage):
    read = lambda path: json.loads(path.read_bytes())
    p = read(stage/'protocol.json')
    out = read(stage/'result.json')
    assert hashed_bytes(stage/'result.json') == '38d5bb74a933908f56c901620546b6a267eeedce6d6c2b3b4cd0238e49f3f414'
    assert out['protocol_sha256'] == hashed_bytes(stage/'protocol.json') == '205f932ccd2d0f593f54d5532841f19106488c640ea4909e1cafbb787f4083c4'
    inputs = {'p4_result':stage.parent/'holding_allocation_cash_prefix/result.json',
              'p5_result':stage.parent/'holding_allocation_lot_budget/result.json',
              'p5_protocol':stage.parent/'holding_allocation_lot_budget/protocol.json'}
    assert all(hashed_bytes(f)==p[k+'_sha256'] for k,f in inputs.items())
    p5 = read(inputs['p5_result'])
    rows = p5['rounding']['orders']
    p4 = read(inputs['p4_result'])['first_admission']['names']
    key = lambda r:(r['native_lots'],F(r['signal_mark_usd']),F(r['limit_usd']))
    assert len(rows)==len(p4)==len({r['security_id'] for r in rows})==p['source_order_count']==63
    assert {r['security_id']:key(r) for r in rows} == {r['security_id']:key(r) for r in p4}
    pos = {r['security_id']:r['budget_lots'] for r in rows if r['budget_lots']}
    assert len(pos)==p['p5_positive_order_count'] and canonical(pos)==p['p5_positive_lots_sha256']
    rows = sorted(rows,key=lambda r:(r['native_lots']*F(r['signal_mark_usd']),r['security_id']))
    base = [r['budget_lots'] for r in rows]
    capmark = max(q*F(r['signal_mark_usd']) for r,q in zip(rows,base))
    assert capmark == F(out['maximum_marked_name_usd'])==F(p['maximum_p5_name_marked_usd'])
    actual=F(p5['money']['settled_cash_usd']); fee=F(p['fee_bps'],10000)
    assert actual==F(p['settled_cash_usd'])==F(out['settled_cash_usd']) and p5['money']['fee_bps']==p['fee_bps']
    group_info = {}
    combined = []
    total_count = 1
    for tag,g in zip(('small_capacity','large_capacity'),(rows[:len(rows)//2],rows[len(rows)//2:])):
        q0 = [r['budget_lots'] for r in g]
        names = [r['security_id'] for r in g]
        cfg = p['groups'][tag]
        assert len(g)==cfg['name_count'] and canonical(sorted(names)) == cfg['sorted_ids_sha256']
        cents = [F(r['signal_mark_usd'])*100 for r in g]
        assert all(v.denominator == 1 for v in cents)
        prices = list(map(int,cents))
        caps = [min(r['native_lots'],capmark//F(r['signal_mark_usd'])) for r in g]
        target = sum(m*v for m,v in zip(prices,q0))
        got = out['groups'][tag]
        assert target==100*F(cfg['marked_budget_usd'])==100*F(got['target_usd'])
        assert all(0<=v<=c for v,c in zip(q0,caps))
        suffix = coefficients(prices,caps,target)
        ways = suffix[0]
        count = ways[target]
        total_count *= count
        r0 = rank(q0,prices,suffix,target)
        assert 0<=r0<count
        selected = vector(1 if r0==0 and count>1 else 0,prices,caps,suffix,target)
        assert (count>1)==got['alternative_exists'] and min(2,count)==got['count_capped_at_two']
        reachable=sum(v>0 for v in ways); multiple=sum(v>1 for v in ways)
        assert (reachable,multiple)==(got['reachable_sums'],got['sums_with_multiple_ways'])
        assert got['changed_names']==sum(v!=m for v,m in zip(q0,selected))
        assert len(got['orders'])==len(g)
        for i,(r,o) in enumerate(zip(g,got['orders'])):
            assert (o['security_id'],o['native_lots'],o['global_cap'],o['p5_lots'],o['witness_lots'],o['rank_in_group'])==(names[i],r['native_lots'],caps[i],q0[i],selected[i],i+1)
            assert F(o['limit_usd'])==F(r['limit_usd']) and F(o['signal_mark_usd'])==F(r['signal_mark_usd'])
        cash(g,selected,got['witness'],actual,fee)
        combined.extend(selected)
        group_info[tag] = dict(target_cents=target,exact_solution_count=count,lexicographic_rank_p5_zero_based=r0,
                               reachable_sums_at_or_below_target=reachable,sums_with_multiple_ways=multiple)
    original = cash(rows,base,out['p5_baseline'],actual,fee)
    witness = cash(rows,combined,out['combined_witness'],actual,fee)
    assert original==F(p5['money']['reserved_usd'])
    ratio = max(F(r['limit_usd'])*(1+fee)/F(r['signal_mark_usd']) for r in rows)
    bound = F(p['marked_budget_usd'])*ratio
    bound_cents = bound * 100
    up = (bound_cents.numerator + bound_cents.denominator - 1) // bound_cents.denominator
    assert bound == F(out['universal_reserve_upper_bound_exact_usd']) and ratio==F(out['maximum_limit_payment_to_mark_ratio'])
    assert up == F(out['universal_reserve_upper_bound_rounded_up_usd'])*100
    assert witness<=bound<=actual and sum(a!=b for a,b in zip(combined,base))==out['combined_changed_names']
    assert (out['status']=='distinct_package_exists')==(total_count>1)==(combined!=base)
    return dict(protocol_sha256=out['protocol_sha256'],result_sha256=hashed_bytes(stage/'result.json'),groups=group_info,
                exact_feasible_joint_packages=total_count,joint_alternatives_excluding_p5=total_count-1,
                witness_lots_sha256=out['combined_witness']['positive_lots_sha256'],changed_names=out['combined_changed_names'],
                baseline_reserved_usd=out['p5_baseline']['reserved_usd'],witness_reserved_usd=out['combined_witness']['reserved_usd'],
                universal_reserve_upper_bound_usd=out['universal_reserve_upper_bound_rounded_up_usd'])

if __name__=='__main__':
    cli=ArgumentParser(description=__doc__)
    cli.add_argument('--stage',type=Path,default=Path(__file__).resolve().parent)
    cli.add_argument('--check',action='store_true')
    args=cli.parse_args()
    text=json.dumps(run(args.stage),indent=2,ensure_ascii=False)+'\n'
    if args.check:
        assert text==Path(__file__).with_name('independent_result.json').read_text()
        print(sha256(text.encode()).hexdigest())
    else:
        print(text,end='')
