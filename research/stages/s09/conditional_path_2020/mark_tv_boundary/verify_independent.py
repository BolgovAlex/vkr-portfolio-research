"""Независимый точный перебор условных маргинальных законов на трех исходах"""
import gzip
import json
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as F
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
BASE = REPO / 'research/stages/s09/conditional_path_2020'
HERE = BASE / 'mark_tv_boundary'
REVIEWED_HEAD = '2851af503e8380fd10f530dc6de8a151e5257b34'
def digest(path):
    return sha256(path.read_bytes()).hexdigest()
def load(path):
    return json.loads(path.read_bytes())
def require(cond, label):
    if not cond:
        raise AssertionError(label)
def rat(x):
    return str(x.numerator)+'/'+str(x.denominator)
def dot(a,b):
    return sum(x*y for x,y in zip(a,b))
def form(b0,b1,e):
    return b0+b1*e

# Вместо плана сопряжения используем четырехмерный многогранник p0,p1,q0,q1
# Для трех исходов TV = max_i |p_i-q_i|, поскольку сумма отклонений равна нулю
rows=[((-1,0,0,0),0,0),((0,-1,0,0),0,0),((1,1,0,0),1,0),
      ((0,0,-1,0),0,0),((0,0,0,-1),0,0),((0,0,1,1),1,0)]
for v in [(1,0,-1,0),(0,1,0,-1),(-1,-1,1,1)]:
    rows.extend([(v,0,1),(tuple(-x for x in v),0,1)])
def active_solution(active):
    a=[[F(x) for x in (*v,c,m)] for v,c,m in active]
    for j in range(4):
        pivot=next((k for k in range(j,4) if a[k][j]),None)
        if pivot is None:
            return
        a[j],a[pivot]=a[pivot],a[j]
        z=a[j][j]
        a[j]=[x/z for x in a[j]]
        for k in range(4):
            if k!=j:
                z=a[k][j]
                a[k]=[x-z*y for x,y in zip(a[k],a[j])]
    x=tuple(r[-2] for r in a)
    dx=tuple(r[-1] for r in a)
    lo,hi=F(0),F(1)
    for v,c,m in rows:
        lhs=dot(v,x)-c
        slope=dot(v,dx)-m
        if slope>0:
            hi=min(hi,-lhs/slope)
        elif slope<0:
            lo=max(lo,-lhs/slope)
        elif lhs>0:
            return
    if lo<=hi:
        return lo,hi,x,dx
all_active=list(combinations(rows,4))
paths={vertex for active in all_active if (vertex:=active_solution(active)) is not None}
# Граничные вершины отдельно разрешают вырожденные случаи e=0 или 1
def obj_paths(m,f):
    const=m[2]-f[2]
    c=(m[0]-m[2],m[1]-m[2],f[2]-f[0],f[2]-f[1])
    return {(lo,hi,const+dot(c,x),dot(c,dx)) for lo,hi,x,dx in paths}
def pick(lines,e):
    return max(a+b*e for lo,hi,a,b in lines if lo<=e<=hi)
def earliest_violation(lines):
    candidates=[]
    for lo,hi,a,b in lines:
        if a+b*lo>=0:
            candidates.append(lo)
        elif b>0 and a+b*hi>=0:
            candidates.append(-a/b)
    return min(candidates) if candidates else None
def mix(stress,other):
    return {(max(l0,l1),min(h0,h1),(4*a0+5*a1)/9,(4*b0+5*b1)/9)
            for l0,h0,a0,b0 in stress for l1,h1,a1,b1 in other
            if max(l0,l1)<=min(h0,h1)}
def kind(root):
    if root==0: return {'kind':'empty','right_endpoint_included':False,'right_endpoint_exact':None}
    if root is None: return {'kind':'full','right_endpoint_included':True,'right_endpoint_exact':'1/1'}
    return {'kind':'open_boundary','right_endpoint_included':False,'right_endpoint_exact':rat(root)}
def dense_log(x):
    with localcontext() as ctx:
        ctx.prec=120
        # Рациональные исходные NAV имеют конечную десятичную запись
        dx=Decimal(x.numerator)/Decimal(x.denominator)
        require(F(dx)==x,'exact decimal NAV')
        ln=dx.ln()
        # Decimal.ln корректно округляет к ближайшему, берем по соседу с каждой стороны
        return F(ln.next_minus()),F(ln.next_plus())
def tails(atoms,alpha):
    # Верхний ES учитывает дробную массу крайнего атома
    atoms=sorted(atoms,reverse=True)
    total=F(0); weighted=F(0); var=None
    for loss,w in atoms:
        if w==0: continue
        take=max(F(0),min(w,alpha-total))
        weighted+=take*loss
        total+=w
        if total>alpha and var is None: var=loss
    require(total==1,'law total')
    return var,weighted/alpha

protocol=load(HERE/'protocol.json')
require(digest(HERE/'protocol.json')=='54457d178d8d456d8d0eaa0644eea9099431d9f4eff0e7987f1a452dc93a6c4e','protocol')
for name,h in protocol['fixed_source_sha256'].items():require(digest(BASE/name)==h,name)
access=load(BASE/'access_law_sensitivity/protocol.json')
data={}
for rel,h in access['book_sha256_relative_to_s09_root'].items():
    path=BASE/rel
    require(digest(path)==h,rel)
    book=json.loads(gzip.decompress(path.read_bytes()))
    ledger=book['ledger']; nav=F(ledger['nav_on_common_last_mark_usd'])
    require(ledger['last_mark']=='2020-12-30' and book['status']=='complete' and ledger['stop'] is None and ledger['common_marks']==ledger['reconciled_marks']==253,'mark status')
    require(nav+F(book['terminal_loss_usd'])==100000,'NAV reconciliation')
    ident=(int(book['regime']),book['forecast'],book.get('access',book.get('variant')))
    require(ident not in data,ident); data[ident]=nav
require(len(data)==36,'36 books')
panels={'series_R26':('published','series_0','series_1'),
        'separated_price_only':('published','separated_0','price_only'),
        'separated_price_and_dividend':('published','separated_0','price_and_dividend')}
candidate=load(HERE/'result.json')
prior=load(BASE/'joint_market_access_sensitivity/result.json')
direct=load(BASE/'nav_mark_tolerance/result.json')
require(set(candidate['panels'])==set(panels) and all(set(x)=={'0','10','25','40'} for x in candidate['panels'].values()),'all 12 rows')
support=access['conditional_support']
report=[]
used=set()
for panel,ids in panels.items():
    for bps in [0,10,25,40]:
        eta=F(bps,10000)
        marked={}
        for g,arm in product(range(3),('ml','fixed')):
            forecast=access['forecasts']['candidate' if arm=='ml' else 'fixed']
            keys=[(g,forecast,i) for i in ids]
            marked[g,arm]=tuple(data[k]*(1+eta if arm=='ml' else 1-eta) for k in keys)
            used.update(keys)
        regimes={g:obj_paths(marked[g,'ml'],marked[g,'fixed']) for g in range(3)}
        lines={j:mix(regimes[1],regimes[j]) for j in (0,2)}
        portfolio=set.union(*lines.values())
        root=earliest_violation(portfolio); region=kind(root)
        e=root if root is not None else F(1)
        row=candidate['panels'][panel][str(bps)]
        require(region==row['nav_strict_tv_region']==row['all_six_strict_tv_region'],(panel,bps,'regions',root))
        require(e==F(row['secondary_gate_epsilon_exact']),'secondary radius')
        nav=row['nav']; nav_value=pick(portfolio,e)
        if root is None: require(nav_value<0,'full endpoint strictly negative')
        elif root==0: require(nav_value>0,'empty, attained positive')
        else: require(nav_value==0,'open, attained zero')
        for side,values in nav['boundary_sign_checks'].items():
            t=F(values['epsilon_exact']); v=pick(portfolio,t)
            require(v==F(values['upper_usd_exact']) and ((t<e and v<0) if side=='below' else (t>e and v>0)),side)
        if region['kind']=='open_boundary':
            require(set(nav['boundary_sign_checks'])=={'below','above'},'both sides')
        for tkey,ref in nav['outside_lines_endpoints_usd_exact'].items():
            for j in (0,2): require(pick(lines[j],F(tkey))==F(ref[str(j)]),'line endpoints')
        witness=nav['evaluation_witness']
        total=F(0); atoms={'ml':[],'fixed':[]}; tvs={}
        require(F(witness['epsilon_exact'])==e,'witness right endpoint')
        for gkey,wit in witness['conditional_couplings'].items():
            g=int(gkey); sw=F(4,9) if g==1 else F(5,9)
            labels=[wit['diag_ml_fixed'],wit['off_ml_fixed']]
            off=F(wit['off_diagonal_mass_exact'])
            require(0<=off<=1 and labels[0][0]==labels[0][1] and labels[1][0]!=labels[1][1],'coupling')
            marginal=[[F(0)]*3 for _ in range(2)]
            for pair,p in zip(labels,(1-off,off)):
                for a,(arm,label) in enumerate(zip(('ml','fixed'),pair)):
                    i=support.index(label)
                    marginal[a][i]+=p
                    val=marked[g,arm][i]
                    total+=(1 if a==0 else -1)*sw*p*val
                    atoms[arm].append((100000-val,sw*p))
            tvs[g]=sum(abs(p-q) for p,q in zip(*marginal))/2
            require(tvs[g]<=e,'witness true marginal TV')
        require(set(tvs)=={1,int(witness['outside_regime'])} and total==nav_value==F(witness['upper_usd_exact']),'witness attainment')
        for t in (F(0),F(1,2),F(1)):
            tkey=rat(t); v=pick(portfolio,t); fwd=direct['panels'][panel][tkey]; delta=row['direct_eta_checks'][tkey]
            require(F(delta['upper_usd_exact'])==v,'grid envelope')
            strict=v<0
            require(delta['strict_nav']==delta['strict_all_six']==strict==(eta<F(fwd['nav']['minimum_signed_root_exact'])), 'direct NAV')
            six=fwd['eta_all_six_boundary_exact']
            require(strict==(six is not None and eta<F(six)),'direct all six')
        logs={k:tuple(dense_log(x) for x in vals) for k,vals in marked.items()}
        # Каждый коэффициент заключен в интервал, монотонность математического ожидания
        # дает нижнюю и верхнюю задачи для каждого маргинального закона
        log_ext=[]
        for side in (0,1):
            reg={g:obj_paths([x[side] for x in logs[g,'ml']],[x[1-side] for x in logs[g,'fixed']]) for g in range(3)}
            log_ext.append({j:(4*pick(reg[1],e)+5*pick(reg[j],e))/9 for j in (0,2)})
            if bps==0:
                for tkey,ref in prior['panels'][panel]['expected_log']['epsilon_probes'].items():
                    for g in range(3):
                        center=F(ref['regime_upper_unscaled_log'][str(g)])
                        # У прежнего результата имеется свой интервал 1e-100
                        val=pick(reg[g],F(tkey))
                        require(val<=center+F(1,10**100) if side==0 else val>=center-F(1,10**100),'old log')
        report_log=row['expected_log']
        for j in (0,2):
            lo,hi=map(F,report_log['outside_lines_unscaled_log_intervals_exact'][str(j)])
            require(lo<=log_ext[0][j]<=log_ext[1][j]<=hi,'outer log interval')
        ll=max(log_ext[0].values()); lh=max(log_ext[1].values()); clo,chi=map(F,report_log['max_unscaled_log_interval_exact'])
        require(clo<=ll<=lh<=chi and chi<0 and report_log['strictly_negative'],'global log interval')
        gap=min(marked[1,'fixed'])-max(marked[1,'ml'])
        tail=row['var_and_es']
        require(gap==F(tail['cross_policy_gap_usd_exact']) and gap>0,'all-laws minimum inter-policy gap')
        require(min(marked[1,'fixed'])==F(tail['stress_min_fixed_nav_usd_exact']) and max(marked[1,'ml'])==F(tail['stress_max_ml_nav_usd_exact']),'extreme stress NAV')
        for arm in atoms:
            sep=min(*marked[0,arm],*marked[2,arm])-max(marked[1,arm])
            require(sep==F(tail['stress_vs_outside_separation_usd_exact'][arm]) and sep>0,'stress strictly worse')
        require(tail['stress_contains_both_tails'] and tail['all_four_risk_deltas_strictly_positive'],'tail status')
        tail_at_witness={}
        for alpha in [F(1,20),F(1,100)]:
            ml=tails(atoms['ml'],alpha); fixed=tails(atoms['fixed'],alpha)
            deltas=[m-f for m,f in zip(ml,fixed)]
            require(min(deltas)>=gap>0 and F(4,9)>alpha,'VaR/ES at witness')
            tail_at_witness[rat(alpha)]=list(map(rat,deltas))
        if bps==0:
            p=prior['panels'][panel]; old=p['growth_threshold_comparison']['at_w_4_9_free_outside']
            require(old['epsilon_root']==(rat(root) if root is not None else None),'joint root')
            require(old['nav_upper_by_outside_regime_at_eps_endpoints']==nav['outside_lines_endpoints_usd_exact'],'joint lines')
            for tkey,probe in p['nav']['epsilon_probes'].items():
                for g in range(3):
                    require(pick(regimes[g],F(tkey))==F(probe['regime_upper_usd'][str(g)]),'joint regime NAV')
            require(gap==F(prior['tail_metrics'][panel]['strict_cross_policy_gap_usd']),'joint gap')
        report.append({'panel':panel,'mark_error_bps':bps,**region,'endpoint_probe':rat(e),'nav_witness_delta_usd':rat(total),'witness_true_marginal_tv':{g:rat(t) for g,t in tvs.items()},'log_upper_approx':float(lh),'stress_gap_usd':rat(gap),'var_es_delta_at_witness_by_tail':tail_at_witness})
require(used==set(data),'each frozen book participates')
for bps in [0,10,25,40]:
    m=[r for r in report if r['mark_error_bps']==bps]
    out=candidate['all_six_across_three_panels'][str(bps)]
    roots=[F(r['right_endpoint_exact']) for r in m if r['kind']=='open_boundary']
    require(out==kind(F(0) if any(r['kind']=='empty' for r in m) else min(roots) if roots else None),'intersection')
receipt={'status':'pass','reviewed_head':REVIEWED_HEAD,'target_hashes':{n:digest(HERE/n) for n in ('README.md','protocol.json','result.json','run.py')},'reviewer_script_sha256':digest(Path(__file__)),'method':'Direct marginal TV polytope in 4 coordinates, all 4-of-12 active sets with exact fractional Gaussian elimination and linear feasibility on [0,1]. Combined regime-vertex objective paths, earliest attainable violation. No repository code imports. Decimal.ln at 120 digits on exact individual NAV and neighbor bracketing, exact rational marginal weights. Strict tail separation plus explicit witness VaR and fractional ES at both tail levels.','active_bases':len(all_active),'admissible_vertex_paths_including_endpoint_degeneracies':len(paths),'book_sha256_verified':len(data),'panel_leaf_uses_including_reuse':3*3*3*2,'fwd_cross_checks':len(report)*3,'unshocked_regime_probe_comparisons_per_metric':3*3*5,'rows':report}
print(json.dumps(receipt, indent=2, ensure_ascii=False))
