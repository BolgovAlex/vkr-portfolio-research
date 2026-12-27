"""Сопоставимые срезы и обязательный выход по журналам R77 без моделирования сделок"""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
SOURCE = HQ/"r77/m04"
LOG = SOURCE/"record"
CAP = 100_000_000_000
PAIRS = ("B-M","B-H","H-M")
MASS = (F(1,9),F(4,9),F(4,9))


def need(ok,*key):
    if not ok:
        raise ValueError(key)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src))


def save(out,name,rows):
    with (out/(name+".csv")).open("x",encoding="utf-8",newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("MATCH",name,len(rows))


def scale(value,base,unit=10000):
    return format(D(value)*unit/base,".6f")


def collect(days):
    hashes = json.loads((LOG/"manifest.json").read_bytes())
    books = {}
    for r in read(SOURCE/"paths.csv"):
        if r["stage"] != "year":
            continue
        j,m = int(r["regime"]),r["model"]
        path = LOG/f"{j}_year_{m}.json.gz"
        data = path.read_bytes()
        need(sha256(data).hexdigest()==hashes[path.name] and F(r["weight"])==MASS[j],j,m)
        book = json.loads(gzip.decompress(data))
        obs = book["observations"]
        n = len(obs)
        need((j,m) not in books and n==int(r["sessions"]) and book["initial"]["nav_micro"]==CAP,
             "coverage",j,m)
        need([a["date"] for a in obs]==days[:n] and days[n-1]==r["last_verified"],j,m,"calendar")
        full = n==len(days)
        need(full==(r["status"]=="COMPLETE")==bool(r["terminal_micro"]),j,m,"end")
        if not full:
            need(book["local"]["reason"]==r["status"]=="REQUIRED_EXIT",j,m,"stop")
        else:
            need(r["terminal_micro"]==r["last_nav_micro"],j,m,"value")
        records = [a["record"]["payload"]["advance"] for a in obs]
        need(records[-1]["account"]["nav_micro"]==int(r["last_nav_micro"]),j,m,"nav")
        books[j,m] = records
    need(set(books)=={(j,m) for j in range(3) for m in "HBM"},"keys")
    return books


def section(records,n):
    nav = records[n-1]["account"]["nav_micro"]
    motion,earned,cost = (sum(r[field+"_micro"] for r in records[:n])
                          for field in ("price","earned","cost"))
    need(nav==CAP+motion+earned-cost,n,"capital")
    return nav,motion,earned,cost


def comparisons(books,days):
    rows = []
    common = min(map(len,books.values()))
    for j in range(3):
        lengths = {m:len(books[j,m]) for m in "HBM"}
        # В последнем режиме общая дата трех счетов совпадает с датой девяти
        cuts = {common:"all"}
        last = min(lengths.values())
        cuts[last] = "all_and_mode" if last==common else "mode"
        if sum(n==len(days) for n in lengths.values())>=2:
            cuts[len(days)] = "annual"
        for n,scope in cuts.items():
            values = {m:section(books[j,m],n) for m,k in lengths.items() if k>=n}
            parts = {}
            for pair in PAIRS:
                left,right = pair.split("-")
                if not {left,right}<=values.keys():
                    continue
                a,b = values[left],values[right]
                gap,motion,earned,cost = parts[pair] = tuple(x-y for x,y in zip(a,b,strict=True))
                need(gap==motion+earned-cost,j,n,pair,"attribution")
                with localcontext() as ctx:
                    ctx.prec = 65
                    log = format((D(a[0])/b[0]).ln()*10000,".6f")
                rows.append(dict(regime=j,scope=scope,date=days[n-1],sessions=n,pair=pair,
                                 left_micro=a[0],right_micro=b[0],gap_micro=gap,price_micro=motion,
                                 earned_micro=earned,extra_fee_micro=cost,gap_bp_start=scale(gap,CAP),
                                 log_diff_bp=log))
            if len(values)==3:
                need(all(x==y+z for x,y,z in zip(*(parts[k] for k in PAIRS),strict=True)),j,n,"bridge")
    return rows


def stops(books,days):
    cases,by_path = {},{}
    for r in read(SOURCE/"exits.csv"):
        j,m,sid = int(r["regime"]),r["model"],r["security_id"]
        key = (j,r["signal"],r["date"],sid)
        price = tuple(int(r[k+"_cents"]) for k in ("mark","limit","close"))
        need(cases.setdefault(key,price)==price and price[2]<price[1],key,"price")
        group = by_path.setdefault((j,m),{})
        need(sid not in group and int(r["shares"])*price[2]*10000==int(r["holding_at_close_micro"]),
             key,m,"shares")
        group[sid] = (key,int(r["shares"]))
    need(set(by_path)=={k for k,v in books.items() if len(v)<len(days)},"stops")
    rows = []
    for (j,m),group in sorted(by_path.items()):
        end = books[j,m][-1]
        a = end["account"]
        need(set(group)==set(end["unfilled_exits"]),j,m,"holdings")
        blocked = 0
        for sid,(key,q) in group.items():
            need(key[2]==a["date"] and a["stock"][sid]==q and a["marks_cents"][sid]==cases[key][2],
                 j,m,sid,"quote")
            blocked += q*cases[key][2]*10000
        equity = sum(q*a["marks_cents"][k]*10000 for k,q in a["stock"].items())
        cash,nav = a["cash_micro"],a["nav_micro"]
        sales,rights = (sum(x["amount_micro"] for x in a[k]) for k in ("unsettled","rights"))
        need(cash+sales+rights+equity==nav and 0<blocked<=equity,j,m,"balance")
        rows.append(dict(regime=j,model=m,date=a["date"],issues=len(group),blocked_micro=blocked,
                         nav_micro=nav,blocked_pct_nav=scale(blocked,nav,100),equity_micro=equity,
                         cash_micro=cash,unsettled_micro=sales,rights_micro=rights))
    print("Unique price cases",len(cases),"orders",sum(map(len,by_path.values())))
    return rows


def coverage(books,days):
    risk = json.loads((LOG/"risk.json").read_bytes())["pairs"]
    rows = []
    for pair in PAIRS:
        left,right = pair.split("-")
        observed = {j for j in range(3) if len(books[j,left])==len(books[j,right])==len(days)}
        known = sum((MASS[j] for j in observed),F(0))
        below = sum((MASS[j] for j in observed if books[j,left][-1]["account"]["nav_micro"]
                     < books[j,right][-1]["account"]["nav_micro"]),F(0))
        high = below + 1-known
        need(risk[pair]["p_x_lower"]==[str(below),str(high)] and
             F(risk[pair]["missing_mass"])==1-known,pair,"weights")
        rows.append(dict(pair=pair,both_complete_mass=known,unknown_mass=1-known,
                         p_left_lower_min=below,p_left_lower_max=high))
    return rows


def main(out):
    days = [d["date"] for d in read(HQ/"r71/layout/sessions.csv")]
    need(len(days)==252 and days==sorted(set(days)),"calendar")
    books = collect(days)
    out.mkdir()
    save(out,"comparisons",comparisons(books,days))
    save(out,"stops",stops(books,days))
    save(out,"coverage",coverage(books,days))


if __name__=="__main__":
    main(Path(sys.argv[1]))
