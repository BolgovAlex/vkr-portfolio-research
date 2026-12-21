"""R24. Фиксированные пакеты США. Сверка полного объема по Close без изменения подач"""
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
import argparse
import csv
import tempfile

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
HOLD = HQ/"r22/results/sol_2/output/full"
TRADE = HQ/"r22/results/terra_a/first_answer/full"
DATES = {"2019-12-31":"2020-01-02","2020-01-31":"2020-02-03"}
RATE = F(3,10000)
NAMES = ("orders.csv","accounts.csv","positions.csv")


def require(ok, *msg):
    if not ok:
        raise ValueError(msg)


def table(file):
    with file.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src,strict=True))


def store(path, rows):
    with path.open("x",encoding="utf-8",newline="") as dest:
        writer = csv.DictWriter(dest,fieldnames=rows[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def receipt(path, base):
    return dict(file=path.relative_to(base).as_posix(),sha256=sha256(path.read_bytes()).hexdigest())


def build(out):
    out.mkdir()
    sources = []
    def load(path,*keys):
        sources.append(receipt(path,HQ))
        rows = table(path)
        result = {tuple(r[k] for k in keys):r for r in rows}
        require(len(result)==len(rows), "duplicate", path)
        return result

    base = ("model","signal")
    key = (*base,"security_id")
    orders = load(HQ/"r20/prefix/archive_orders.csv",*key)
    fills = load(TRADE/"fills.csv",*key)
    fees = load(TRADE/"expected_cost.csv",*key)
    holdings = load(HOLD/"holdings.csv",*key)
    states = load(HOLD/"state.csv",*base)
    cash = load(HQ/"r23/cash.csv",*base)
    daily = load(HOLD/"expected_daily.csv","book","date")
    prices = {s:load(HQ/"r21/market"/s/"closes.csv","date","security_id") for s in DATES}
    require(len(orders)==67 and orders.keys()==fills.keys()==fees.keys()<=holdings.keys(),"trades")
    require(len(holdings)==106 and states.keys()==cash.keys()=={(m,s) for s in DATES for m in "HBM"},"states")
    pos, submitted, accounts = [],[],[]
    pools = defaultdict(list)
    for (model,signal),state in sorted(states.items()):
        execution = DATES[signal]
        book = daily[model,execution]
        funds = cash[model,signal]
        packet = dict(model=model,signal=signal,execution=execution)
        equity,pre,paid,pending,fee,reserve,count = 0,0,0,0,0,0,0
        for k,r in sorted(holdings.items()):
            if k[:2] != (model,signal):
                continue
            sid = k[2]
            held = int(r["held_shares"])
            price = prices[signal][execution,sid]
            C = F(price["close_usd"])
            require(price["status"]=="conditional_nominal_vendor_close" and C>0 and held>=0,k)
            item = dict(**packet,security_id=sid,held=held,close_usd=C)
            pos.append(dict(**item,signal_mark_usd=r["mark_usd"]))
            equity += held*C
            pre += held*F(r["mark_usd"])
            if k not in orders:
                continue
            order = orders[k]
            signed = int(order["signed_order"])
            Q, d = abs(signed), 1 if signed>0 else -1
            L = F(order["order_limit_usd"])
            require(all(t[k]["execution"]==execution for t in (orders,fills,fees)),k,"date")
            require(int(order["held_at_signal"])==held and F(order["signal_mark_usd"])==F(r["mark_usd"]),k)
            require(Q>0 and held+signed>=0 and L>0 and d*(L-C)>=0,k,"limit")
            require(int(fills[k]["archived_fill"])==signed and F(fills[k]["fill_price_usd"])==C,k,"fill")
            cost = Q*C*RATE
            require(cost==F(fees[k]["commission_usd"]),k,"commission")
            pools[execution,sid,d].append((model,L,C,Q))
            submitted.append(dict(**item,side="BUY" if d==1 else "SELL",qty=Q,limit_usd=L,archive_fee_usd=cost))
            count += 1
            fee += cost
            if d==1:
                reserve += Q*L*(1+RATE)
                paid += Q*C+cost
            else:
                pending += Q*C-cost
            equity += signed*C
        start = F(state["settled_usd"])
        pay = F(funds["payment_usd"])
        nav0 = F(state["nav_usd"])
        require(F(state["unsettled_usd"])==0 and pre+start+F(state["rights_usd"])==nav0,packet,"signal")
        require(count==int(funds["orders"]) and execution==funds["execution"],packet,"count")
        require(paid<=reserve<=start and (start,reserve,paid,pending)==tuple(
            F(funds[name]) for name in ("cash_usd","reserve_usd","spent_usd","sales_pending_usd")),packet,"cash")
        close_cash = start-paid+pay
        rights = F(book["archive_rights_usd"])
        nav = close_cash+pending+rights+equity
        require((close_cash,pending,equity,nav)==tuple(F(book["archive_"+name+"_usd"]) for name in
                ("settled","unsettled","equity","nav")),packet,"archive")
        accounts.append(dict(**packet,orders=count,signal_nav_usd=nav0,signal_cash_usd=start,
                             reserved_usd=reserve,payment_after_trades_usd=pay,closing_rights_usd=rights,
                             archive_cash_usd=close_cash,archive_pending_usd=pending,archive_equity_usd=equity,
                             archive_fee_usd=fee,archive_nav_usd=nav))
    require(len(submitted)==67 and len(pos)==106 and len(pools)==32,"coverage")
    for group,entries in pools.items():
        require(len({(l,c) for m,l,c,q in entries})==1,group,"different limit or Close")
    for name,rows in zip(NAMES,(submitted,accounts,pos)):
        store(out/name,rows)
    store(out/"sources.csv",sources)
    store(out/"kit.csv",[receipt(out/n,out) for n in NAMES])


def verify(folder):
    for name in (*NAMES,"kit.csv","sources.csv"):
        require((HERE/"inputs"/name).read_bytes()==(folder/name).read_bytes(),"mismatch",name)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        folder = args.out or Path(work)/"input"
        build(folder)
        if not args.out:
            verify(folder)
    print("PASS R24 archive 67 orders, 32 common keys, 106 positions, 6 accounts")
