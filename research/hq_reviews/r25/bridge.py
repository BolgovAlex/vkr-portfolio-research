"""Разница между двумя уже сохраненными расчетами США, без изменения портфелей"""
import argparse
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pilot import HERE,HQ,ARCHIVE,BOOKS,read,write,require,sha,packets

NEW = HERE/"pilot/nominal"
BASE = HQ/"r20/prefix"
KEY = ("model","signal","security_id")
DAILY = ("book","date")
PARTS = ("settled","unsettled","rights","equity","nav")


def money(x):
    require((x*1000000).denominator==1,"micro USD",x)
    return format(Decimal(x.numerator)/Decimal(x.denominator),".6f")


def changes():
    before = packets.unique(read(BASE/"archive_orders.csv"),KEY)
    fixed = packets.unique(read(BASE/"expected_orders.csv"),KEY)
    prior = packets.unique(read(ARCHIVE/"prefix/holdings.csv"),KEY)
    current = packets.unique([r for m in BOOKS for r in read(NEW/m/"signals.csv")],KEY)
    sent = packets.unique(read(NEW/"full/orders.csv"),KEY)
    require(fixed.keys()==prior.keys()==current.keys() and before.keys()<=fixed.keys(),"book keys")
    require({k for k,v in current.items() if int(v["sent"])}==sent.keys(),"submitted")
    output = []
    for k,item in current.items():
        old = int(before[k]["signed_order"]) if k in before else 0
        order = int(item["sent"])
        if order:
            require(int(sent[k]["signed_order"])==order,"sent",k)
        base = fixed[k]
        values = (old,int(base["published_control_sent_signed"]),order)
        qty,raw = int(prior[k]["held_shares"]),int(base["control_raw_signed"])
        if len(set(values))!=1 or qty!=int(item["held_shares"]) or raw!=int(item["raw"]):
            output.append(dict(zip(KEY,k),archive_held=qty,own_held=item["held_shares"],
                        fixed_raw=raw,own_raw=item["raw"],archive_sent=old,fixed_sent=values[1],own_sent=order))
    return output


def difference():
    prior,own = [packets.unique(read(folder/"expected_daily.csv"),DAILY)
                 for folder in (ARCHIVE/"full",NEW/"full")]
    require(prior.keys()==own.keys() and len(own)==69,"calendar keys")
    output = []
    for k,a in prior.items():
        b = own[k]
        delta = {f:F(b["archive_"+f+"_usd"])-F(a["archive_"+f+"_usd"]) for f in PARTS}
        require(sum(delta[f] for f in PARTS[:-1])==delta["nav"],"identity",k)
        output.append(dict(zip(DAILY,k),archive_nav=a["archive_nav_usd"],own_nav=b["archive_nav_usd"],
                      **{f+"_delta_usd":money(v) for f,v in delta.items()}))
    return output


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        target = args.out or Path(tmp)/"comparison"
        target.mkdir()
        orders,daily = changes(),difference()
        for name,rows in (("orders.csv",orders),("daily.csv",daily)):
            write(target/name,rows)
            if not args.out:
                require(sha(target/name)==sha(HERE/"comparison"/name),"comparison",name)
        print("PASS comparison",len(orders),"diagnostic keys,",len(daily),"NAV differences including zeros")
