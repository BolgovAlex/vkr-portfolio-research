"""Воспроизведение границ денежных разрывов по данным счета, без заявок и оптимизации"""
from fractions import Fraction as F


def verify(hq,read):
    raw=hq/"r63/fixed"
    output=hq/"r65/results/sol_4/output"
    settlements=read(hq/"r25/results/terra_b/final/settlements.csv")
    releases={r["sale_date"]:r["first_open_strictly_after"] for r in settlements}
    caps={}
    volumes={m:{} for m in "HBM"}
    for r in read(raw/"orders.csv"):
        n=int(r["fill"])
        if not n:
            continue
        p,l=int(r["close_cents"]),int(r["limit_cents"])
        key="/".join([r["date"],r["security_id"],"buy" if n>0 else "sell"])
        cap=F(abs(l-p)*10000,p)
        caps[key]=min(cap,caps.get(key,cap))
        date=r["date"] if n>0 else releases[r["date"]]
        assert key not in volumes[r["model"]]
        volumes[r["model"]][key]=(date,F(abs(n)*p*(10003 if n>0 else 9997),10000))
    checks={}
    for r in read(hq/"r63/results/sol_3/output/packages.csv"):
        m=r["model"]
        for phase,t,field in (("submit","signal","reserve_slack_micro"),
                              ("debit","execution","execution_slack_micro")):
            d=r[t]
            checks["/".join((m,d,phase))]=(int(r[field]),
                {k:q for k,(date,q) in volumes[m].items() if date<=d})
    assert len(checks)==24
    last={r["model"]:int(r["nav"]) for r in read(raw/"daily.csv") if r["date"]=="2020-04-30"}
    def loss(model,key):
        return volumes[model].get(key,("",0))[1]
    # Одна проверка кассы ограничивает совместную потерю B на старых сделках
    reported={r["pair"]:r for r in read(output/"joint_bounds.csv")}
    for m in "MH":
        row=reported["B-"+m]
        budget,exposure=checks[row["certificate_check"]]
        remaining=sum(max(0,loss("B",k)-loss(m,k)-exposure.get(k,0))*v for k,v in caps.items())
        assert budget+remaining==F(row["max_gain_bound_micro"])<last["B"]-last[m]
        assert last["B"]-last[m]-budget-remaining==F(row["remaining_gap_bound_micro"])
    witnesses=read(output/"joint_witnesses.csv")
    touch=F(reported["H-M"]["exact_touch_bp"])
    gain={k:loss("M",k)-loss("H",k) for k in caps}
    attainable=sum(max(0,gain[k])*min(v,touch) for k,v in caps.items())
    assert attainable==last["M"]-last["H"]
    assert any(gain[k]>0 and caps[k]>=touch for k in caps)
    trials=[]
    for scenario in ("TOUCH","CROSS","WHOLE_BP_CROSS"):
        items=[r for r in witnesses if r["scenario"]==scenario]
        rate={r["key"]:F(r["shift_bp"]) for r in items}
        assert len(rate)==len(items) and all(0<=q<=caps[k] for k,q in rate.items())
        gap=last["H"]-last["M"]+sum(gain[k]*q for k,q in rate.items())
        if scenario=="TOUCH":
            assert gap==0 and max(rate.values())==touch
        else:
            assert gap>0 and max(rate.values())==touch//1+1
        if scenario=="WHOLE_BP_CROSS":
            assert all(q.denominator==1 for q in rate.values())
        slacks={check:budget-sum(exposed.get(k,0)*q for k,q in rate.items())
                for check,(budget,exposed) in checks.items()}
        assert min(slacks.values())>=0
        trials.append(dict(scenario=scenario,keys=len(rate),max_bp=str(max(rate.values())),
                           h_minus_m_micro=str(gap),tested=len(slacks),min_slack_micro=str(min(slacks.values()))))
    return trials
