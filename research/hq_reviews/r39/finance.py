"""Затраты на обязательный выход, уровни ограничений и 60 сценариев Келли"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r39.joint import (
    Q, X, A, L, MODELS, index, rows, read_table, require, text, emit, prepare_short,
)

FEE = Q(3,10000)
CAP = Q(1,10)


def compare(row, **expected):
    for k,v in expected.items():
        require(Q(row[k]) == v, k, row[k], v)


def cash(calls):
    books = index(rows(X/"r35/inputs/books.csv"),("model",))
    limits = index(rows(X/"r35/inputs/limits.csv"),("model","security_id"))
    sums = index(rows(L/"scenarios.csv"),("model","case"))
    detail = index(rows(L/"issues.csv"),("model","case","security_id"))
    thresholds = index(rows(L/"thresholds.csv"),("model","security_id"))
    require((len(sums),len(detail),len(thresholds))==(9,177,62),"coverage")
    result = []
    for m in MODELS:
        files = calls[m].bound.packet.files
        state, = read_table(files["state.csv"])
        holdings = index(read_table(files["holdings.csv"]),("security_id",))
        nav, settled = Q(state["nav_usd"]), Q(state["settled_usd"])
        nominal = {i:int(r["held_shares"])*Q(r["mark_usd"]) for (i,),r in holdings.items()}
        rights = sum(Q(t["amount_usd"]) for t in rows(X/"r37/results/terra_b/output/rights.csv") if t["model"]==m)
        require(nav==settled+sum(nominal.values())+rights, m, "NAV")
        inactive = {i:nominal[i] for k,i in limits if k==m}
        at_limit = sum(int(holdings[i,]["held_shares"])*Q(limits[m,i]["sell_limit_cents"])/100 for i in inactive)
        total = sum(inactive.values())
        compare(books[m,],nav_usd=nav,cash_usd=settled,inactive_usd=total)
        for tag,gross in (("BEFORE",0),("AT_MARK",total),("AT_LIMIT",at_limit)):
            net = gross*(1-FEE)
            values = {i:(0 if gross and i in inactive else v) for i,v in nominal.items()}
            shares = sum(values.values())
            post = settled+net+rights+shares
            slacks = {i:CAP*post-v for i,v in values.items()}
            for i,v in values.items():
                compare(detail[m,tag,i],value_usd=v,slack_10_usd=slacks[i],weight=v/post)
            surplus = 8*CAP*post-shares
            r = sums[m,tag]
            compare(r,nav_usd=post,settled_usd=settled,prior_unsettled_usd=0,exit_receivable_usd=net,
                    unsettled_usd=net,rights_usd=rights,gross_exit_usd=gross,commission_usd=FEE*gross,
                    loss_usd=nav-post,equity_usd=shares,equity_weight=shares/post,
                    slack_80_usd=surplus,min_slack_10_usd=min(slacks.values()))
            require(surplus>0 and min(slacks.values())>0 and r["submission"]=="STOP",m,tag)
            result.append(dict(model=m,case=tag,nav_usd=text(post),cash_usd=text(settled),
                               pending_usd=text(net),loss_usd=text(nav-post),slack80_usd=text(surplus),
                               slack10_usd=text(min(slacks.values())),tightest=min(slacks,key=slacks.get)))
        for i,v in {"":shares,**values}.items():
            t = thresholds[m,i]
            cap = CAP if i else 8*CAP
            compare(t,exposure_usd=v,cap=cap,interval_low_loss_usd=total*FEE,interval_high_loss_usd=nav-post)
            if v:
                loss = nav-v/cap
                compare(t,nav_at_equality_usd=v/cap,loss_at_equality_usd=loss,
                        additional_loss_vs_mark_sale_usd=loss-total*FEE,proceeds_at_equality_usd=total-loss)
                require(loss>nav-post and t["status"]=="ABOVE_INTERVAL",m,i)
            else:
                require(t["status"]=="ZERO_EXPOSURE" and not t["nav_at_equality_usd"],m,i)
            require(t["reachable"]=="False",m,i)
    return result


def near(r, **items):
    for k,v in items.items():
        require(abs(Q(r[k])-v)<=Q(1,2*10**24),k,r[k],v)


def fees(calls):
    keys = ("model","interpolation","current")
    series = index(rows(A/"scenarios.csv"),keys+("scenario",))
    summary = index(rows(A/"summary.csv"),keys)
    checks = index(rows(A/"feasibility.csv"),keys)
    require(len(series)==480 and len(summary)==len(checks)==8,"scenarios")
    result = []
    for key,r in summary.items():
        m,mode,representation = key
        require(m in ("H","B") and representation in ("exact","binary64"),key)
        packet = calls[m].bound.packet
        matrix = read_table(packet.matrices[mode])
        ids = json.loads(packet.lock)["ids"]
        require(len(matrix)==60 and list(matrix[0])==ids,key)
        state, = read_table(packet.files["state.csv"])
        nav = Q(state["nav_usd"])
        weights = {}
        for pos in read_table(packet.files["holdings.csv"]):
            w = Q(pos["mark_usd"])*int(pos["held_shares"])/nav
            weights[pos["security_id"]] = w if representation=="exact" else Q(float(w))
        charge = FEE*sum(v for i,v in weights.items() if i not in ids)
        total = sum(weights[i] for i in ids)
        remaining = 1-charge
        maximum = max(weights[i] for i in ids)
        values = []
        for n,row in enumerate(matrix,1):
            value = remaining-total+sum(weights[i]*(1+Q(float(row[i]))) for i in ids)
            t = series[*key,str(n)]
            near(t,before_fee=value+charge,exit_fee=charge,multiplier=value)
            require(t["below_one"]==str(value<1),key,n)
            values.append(value)
        spread = max(values)-min(values)
        below = sum(x<1 for x in values)
        before = sum(x+charge<1 for x in values)
        near(r,minimum=min(values),maximum=max(values),mean=sum(values)/60,fee=charge,fee_bp=charge*10000,
             below_one=below,below_one_before_fee=before,spread=spread,fee_pct_of_spread=100*charge/spread)
        near(checks[key],capital=remaining,issue_margin=CAP*remaining-maximum,stock_margin=8*CAP*remaining-total)
        require(r["feasible"]=="True" and min(values)>0 and maximum<=CAP*remaining and total<=8*CAP*remaining,key)
        result.append(dict(model=m,interpolation=mode,current=representation,fee_bp=r["fee_bp"],
                           fee_pct_of_spread=r["fee_pct_of_spread"],below_before=before,below_after=below))
    return result


if __name__=="__main__":
    out = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as work:
        calls = prepare_short.checked(Path(work)/"packets")
        emit(out/"exits.csv",cash(calls))
        emit(out/"fees.csv",fees(calls))
    print("MATCH 9 valuations, 177 holdings, 62 thresholds, 480 multipliers and 8 fee ratios")
