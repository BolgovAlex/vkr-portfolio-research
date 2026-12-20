"""Whole-share cells and submissions. No fills, portfolio transitions or optimization."""
from decimal import Decimal as D, localcontext, ROUND_CEILING, ROUND_FLOOR
from data import Q, need


def dec(q):
    return D(q.numerator)/D(q.denominator)


def money_test(p,n,nav):
    if not n:
        return ('','','')
    c=p*n/nav
    num=float(c)
    with localcontext() as ctx:
        ctx.prec=40
        text=int(dec(nav)*D(str(num))/dec(p))
    return int(nav*c/p)-n,int(nav*Q(num)/p)-n,text-n


def one(case,k,i,p,n,nav):
    """Tight bounds use equalities when certified, not rounded decimal centers."""
    if case['status']!='PASS':
        return 'UNKNOWN',None,None,None
    if i>=16:
        return 'exit',Q(),Q(),None
    need(case['ids'][i]==k,'coordinate')
    f=case['face'][i]
    l,u=map(Q,case['x_bounds'][i])
    need(0<=l<=u,'enclosure')
    slack=None
    if f=='hold':
        c=p*n/nav
        if case['current']=='binary64':
            c=Q(float(c))
        slack=Q(case['margin'][k])
        need(n>0 and l<=c<=u and c==Q(case['current_weights'][i]) and slack>0,'hold witness')
        l=u=c
    if f=='zero':
        need(l==u==0,'zero witness')
    return f,l*nav/p,u*nav/p,slack


def decide(boxes):
    """Return proof class, absolute target and an optional stopping cause."""
    if len(boxes)!=4 or any(g=='UNKNOWN' for g,_,_,_ in boxes):
        return 'UNKNOWN',None,'uncertified_system'
    if all(g=='hold' and m is not None and m>0 for g,l,u,m in boxes):
        # The caller binds both exact variants to n*p/N and checks all four IDs.
        return 'HOLD',None,''
    low=min(l for _,l,u,_ in boxes)
    high=max(u for _,l,u,_ in boxes)
    m=int(low)
    if low>=0 and high<m+1:
        return 'CELL',m,''
    return 'UNKNOWN',None,'integer_boundary'


def classify(f,n):
    if f=='zero':
        return 'LIQUIDATE' if n else 'ZERO'
    if f in ('buy','upper_buy'):
        return 'BUY'
    if f in ('sell','upper_sell'):
        return 'SELL'
    return f.upper()


def positions(archive,record):
    state,cases=record['state'],record['cases']
    model,day=state['model'],state['day']
    need([(c['rounding'],c['current']) for c in cases]==
         [(a,b) for a in ('separate','once') for b in ('exact','binary64')],'four variants')
    nav=Q(state['nav_usd'])
    ids=state['ids']+state['outside']
    by_id={}
    for i,k in enumerate(ids):
        row=state['positions'][k]
        p,n=Q(row['price']),row['held']
        exact,binary,txt=money_test(p,n,nav)
        boxes=[one(c,k,i,p,n,nav) for c in cases]
        rule,m,cause=decide(boxes)
        if rule=='HOLD':
            need(all(boxes[j][1]==boxes[j][2]==n for j in (0,2)) and n>0,'exact anchors')
            m=n
        faces={z[0] for z in boxes}
        face=faces.pop() if len(faces)==1 else 'UNKNOWN'
        cls=classify(face,n)
        labels=['sep_exact','sep_binary','once_exact','once_binary']
        diagnostic={}
        for tag,(g,l,u,slack) in zip(labels,boxes):
            diagnostic[tag+'_lots']='' if l is None or int(l)!=int(u) else int(l)
        valid=all(b[1] is not None for b in boxes)
        lo=min(b[1] for b in boxes) if valid else None
        hi=max(b[2] for b in boxes) if valid else None
        by_id[k]=dict(model=model,signal=day,security_id=k,ticker=state['tickers'][i] if i<16 else '',
            held=n,price=str(p),face=face,classification=cls,near_r15=int((model,day,k) in archive.near),
            exact_delta=exact,binary_ratio_delta=binary,binary_text_delta=txt,
            archive_raw=row['raw_delta'],archive_sent=row['submitted'],rule=rule,
            quantity=m if m is not None else '',control_raw=m-n if m is not None else '',
            control_sent='',archive_limit='',control_limit='',reason=cause,
            margin_min=str(min(b[3] for b in boxes)) if rule=='HOLD' else '',
            shares_lower=str(lo) if valid else '',shares_upper=str(hi) if valid else '',
            archived_shares=str(nav*Q(row['archived_weight'])/p),**diagnostic)
    return by_id


def submit(rows,cash,field):
    # Literal Decimal(40) reserve and limit arithmetic, sales never finance buys.
    with localcontext() as ctx:
        ctx.prec=40
        sells,buys=[],[]
        for k,r in sorted(rows.items()):
            p=dec(Q(r['price']))
            qty=r[field]
            need(type(qty) is int and r['held']+qty>=0,'number of shares')
            if qty<0:
                sells.append((k,qty,(p*D('0.95')).quantize(D('.01'),rounding=ROUND_CEILING)))
            if qty>0:
                buys.append((k,qty,(p*D('1.05')).quantize(D('.01'),rounding=ROUND_FLOOR)))
        fee=D('1.0003')
        reserve=sum((n*limit*fee for _,n,limit in buys),D())
        scale=min(D(1),dec(cash)/reserve) if reserve else D(1)
        rounded=[(k,int(n*scale),lim) for k,n,lim in buys if int(n*scale)]
        spent=sum((n*limit*fee for _,n,limit in rounded),D())
        need(0<=spent<=dec(cash) and 0<=scale<=1,'purchase reserve')
        return [(k,n,Q(lim)) for k,n,lim in sells+rounded],Q(reserve),Q(spent),str(scale)


def bind(rows,lines,field):
    sent={k:(n,l) for k,n,l in lines}
    for k,z in rows.items():
        qty,price=sent.get(k,(0,''))
        if field=='archive':
            need(z['archive_sent']==qty,'N2 signed order')
        z[field+'_sent']=qty
        z[field+'_limit']=str(price)


def packet(archive,record,actual):
    state=record['state']
    model,day=key=state['model'],state['day']
    rows=positions(archive,record)
    nav,cash=Q(state['nav_usd']),Q(state['available_usd'])
    base,res,spent,scale=submit(rows,cash,'archive_raw')
    need(base==[(k,Q(q),Q(p)) for k,q,p in actual],'archive line/order/limit')
    bind(rows,base,'archive')
    for k,row in rows.items():
        old=archive.hq[model,day,k]
        need((Q(row['archive_limit']) if row['archive_limit'] else None)==
             (Q(old['limit']) if old['limit'] else None),'R17 price')
    hq,n2=archive.cash[key],archive.decisions[key]
    need(nav==Q(hq['nav_usd']) and cash==Q(hq['cash_usd']),'HQ NAV and cash')
    need(res==Q(hq['raw_reserve_usd'])==Q(n2['buy_reserve_before_scaling_usd']) and
         spent==Q(hq['sent_reserve_usd'])==Q(n2['submitted_buy_reserve_usd']) and
         Q(scale)==Q(n2['buy_scale']),'HQ/N2 reserve')
    unknown=[k for k,r in rows.items() if r['rule']=='UNKNOWN']
    info=dict(model=model,signal=day,status='UNKNOWN' if unknown else 'PASS',nav=str(nav),cash=str(cash),
              archive_reserve=str(res),archive_sent_reserve=str(spent),control_reserve='',control_sent_reserve='',
              changed_sent='',archive_lines=len(base),control_lines='',archive_scale=scale,control_scale='',
              unresolved='|'.join(unknown),changed_raw='',archive_remaining=str(cash-spent),control_remaining='')
    if not unknown:
        control,r0,r1,s=submit(rows,cash,'control_raw')
        bind(rows,control,'control')
        info.update(control_reserve=str(r0),control_sent_reserve=str(r1),control_scale=s,
                    control_lines=len(control),control_remaining=str(cash-r1),
                    changed_raw=sum(v['archive_raw']!=v['control_raw'] for v in rows.values()),
                    changed_sent=sum(v['archive_sent']!=v['control_sent'] for v in rows.values()))
    return list(rows.values()),info
