"""Воспроизведение из двух журналов без повторной выдачи решений"""
from csv import DictReader, DictWriter
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import gate as g
import control

CAPITAL = 100000000000
BALANCES = ("cash","stock","pending","rights","nav")
FLOWS = ("price","earned","paid","cost","turnover")
PAIRS = ("B-M","B-E","H-E","M-E","E-C")


def fmt(n):
    return format(n,".12f")


def usd(micro):
    return format(D(micro)/1000000,".6f")


def save_csv(file,rows):
    with file.open("x",encoding="utf-8",newline="") as out:
        writer = DictWriter(out,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def balance(model,account,step=None):
    value = sum(account["marks_cents"][s]*q*10000 for s,q in account["stock"].items())
    due = sum(v["amount_micro"] for v in account["unsettled"])
    claims = sum(v["amount_micro"] for v in account["rights"])
    g.need(account["cash_micro"]+value+due+claims==account["nav_micro"],account["date"])
    row = dict(model=model,date=account["date"],cash_micro=account["cash_micro"],stock_micro=value,
               pending_micro=due,rights_micro=claims,nav_micro=account["nav_micro"])
    for k in FLOWS:
        row[k+"_micro"] = step[k+"_micro"] if step is not None else ""
    return row


def accounts(model,rows):
    days = [balance(model,rows[0]["request"]["account"])]
    packages = []
    deps = []
    for row in rows:
        result = row["response"]
        if row["kind"]=="decision":
            packages.append(dict(model=model,signal=row["signal"],orders=len(result["orders"]),
                                 reserve_micro=result["reserve_micro"],cash_micro=days[-1]["cash_micro"]))
            continue
        step = result["advance"]
        days.append(balance(model,step["account"],step))
        if "joint" in result:
            deps.append(dict(model=model,**result["joint"]["dependency"]))
        case = packages[-1]
        if "execution" not in case:
            fills = result["market"]["fills"]
            g.need(len(fills)==case["orders"],("FILL_COVERAGE",row["signal"]))
            case.update(execution=row["date"],fills=sum(x["filled"]!=0 for x in fills),
                        cost_micro=step["cost_micro"],turnover_micro=step["turnover_micro"])
        else:
            g.need(not result["market"]["fills"] and not step["turnover_micro"] and not step["cost_micro"],
                   ("OUTSIDE_PACKET",row["date"]))
    g.need(len(days)==253 and len(packages)==12 and len(deps)==3,model)
    return days,packages,deps


def summarize(model,days,calendar):
    g.need([r["date"] for r in days]==calendar and len(calendar)==len(set(calendar))==253 and
           calendar==sorted(calendar) and calendar[0]=="2019-12-31" and calendar[-1]=="2020-12-30",model)
    g.need(int(days[0]["nav_micro"])==int(days[0]["cash_micro"])==CAPITAL,model)
    prev = high = CAPITAL
    maximum = D(0)
    exposures = []
    totals = {k:0 for k in FLOWS}
    for r in days[1:]:
        amount = lambda f:int(r[f+"_micro"])
        nav = amount("nav")
        g.need(nav>0 and nav==sum(amount(k) for k in BALANCES[:-1]) and
               nav==prev+amount("price")+amount("earned")-amount("cost"),(model,r["date"]))
        for k in FLOWS:
            totals[k] += amount(k)
        if model=="C":
            g.need(nav==amount("cash")==CAPITAL and not any(amount(k) for k in FLOWS+BALANCES[1:-1]),"C")
        exposures.append(D(amount("stock"))/nav)
        high = max(nav,high)
        maximum = max(maximum,D(high-nav)/high)
        prev = nav
    return dict(model=model,end_nav_micro=prev,end_nav_usd=usd(prev),cost_usd=usd(totals["cost"]),
                turnover_usd=usd(totals["turnover"]),growth_log_bp=fmt(10000*(D(prev)/CAPITAL).ln()),
                drawdown_pct=fmt(100*maximum),stock_min_pct=fmt(min(exposures)*100),
                stock_mean_pct=fmt(100*sum(exposures)/len(exposures)),stock_max_pct=fmt(max(exposures)*100),
                closes_over_80=sum(x>D("0.8") for x in exposures),
                turnover_pct_initial=fmt(100*D(totals["turnover"])/CAPITAL),
                cost_bp_initial=fmt(10000*D(totals["cost"])/CAPITAL),
                **{k+"_micro":totals[k] for k in FLOWS})


def contrasts(annual):
    table = []
    lookup = {r["model"]:r for r in annual}
    for pair in PAIRS:
        a,b = (lookup[m] for m in pair.split("-"))
        row = dict(pair=pair,gap_micro=a["end_nav_micro"]-b["end_nav_micro"])
        row["gap_usd"] = usd(row["gap_micro"])
        row["cost_usd"] = usd(a["cost_micro"]-b["cost_micro"])
        row["log_bp"] = fmt(10000*(D(a["end_nav_micro"])/b["end_nav_micro"]).ln())
        for field in ("drawdown_pct","turnover_pct_initial","cost_bp_initial"):
            key = field.replace("pct","pp")
            row[key] = fmt(D(a[field])-D(b[field]))
        for k in ("price_micro","earned_micro","cost_micro"):
            row[k] = a[k]-b[k]
        g.need(row["gap_micro"]==row["price_micro"]+row["earned_micro"]-row["cost_micro"],pair)
        table.append(row)
    return table


def receipt():
    status = g.read(g.RECORD/"status.json")
    g.need(status["status"]=="COMPLETE" and status["trial"]==g.TRIAL and
           (status["attempts"],status["optimizer"],status["decisions"],status["transitions"])==(1,0,48,1008),
           "INCOMPLETE")
    g.need([(r["path"],r["model"]) for r in status["steps"]]==list(g.ANNUAL) and
           all((r["decisions"],r["transitions"],r["accepted"],r["status"],r["last_close"])==
               (12,252,252,"OK","2020-12-30") for r in status["steps"]),"BAD_SEQUENCE")
    start = g.read(g.START)
    mark = status["start"]
    g.need(isinstance(mark,str) and len(mark)==40 and all(c in "0123456789abcdef" for c in mark),"START")
    g.need(g.git("merge-base",mark,"HEAD")==mark and
           g.git("rev-parse",mark+":"+g.rel(g.START))==g.git("hash-object",str(g.START)),"ORIGIN")
    parent = g.git("show","-s","--format=%P",mark)
    g.need(len(parent)==40 and start["trial"]==g.TRIAL and start["parent"]==parent and
           start["approval"]==g.digest(g.APPROVAL) and
           g.git("diff","--name-only",parent,mark)==g.rel(g.START),"START_MARK")
    reviewed = g.git("show","-s","--format=%P",parent)
    g.need(len(reviewed)==40 and g.git("diff","--name-only",reviewed,parent)==g.rel(g.APPROVAL) and
           g.git("rev-parse",parent+":"+g.rel(g.APPROVAL))==g.git("hash-object",str(g.APPROVAL)) and
           g.APPROVAL.read_bytes()==g.canonical(g.admission(reviewed)) and
           g.MANIFEST.read_bytes()==g.canonical(g.program()) and
           g.git("rev-parse",reviewed+":"+g.rel(g.MANIFEST))==g.git("hash-object",str(g.MANIFEST)),
           "ADMISSION")


def report(folder):
    receipt()
    days = {}
    packages,dependencies = [],[]
    for model in "CE":
        rows,proof = control.replay(g.RECORD,model)
        g.need(g.read(g.RECORD/("audit_"+model+".json"))==proof,model)
        days[model],orders,deps = accounts(model,rows)
        packages.extend(orders)
        dependencies.extend(deps)
    # Архив сравнения доступен только при проверке уже полученных журналов
    comparison = g.HQ/"r68/shared/accounts.csv"
    g.need(g.digest(comparison)=="9bf78fa037e827b08392dae3fdcd25ca85b659c9aaea2788525f905b16b90d9f","REFERENCE")
    with comparison.open(newline="",encoding="utf-8") as file:
        old = list(DictReader(file))
    for model in "HBM":
        days[model] = [r for r in old if r["model"]==model]
    dates = [r["date"] for r in days["C"]]
    with localcontext() as ctx:
        ctx.prec = 60
        annual = [summarize(m,days[m],dates) for m in "HBMEC"]
        paired = contrasts(annual)
    folder.mkdir()
    save_csv(folder/"accounts.csv",days["C"]+days["E"])
    save_csv(folder/"packages.csv",packages)
    save_csv(folder/"dependencies.csv",dependencies)
    save_csv(folder/"annual.csv",annual)
    save_csv(folder/"pairs.csv",paired)
    print("MATCH 4 journals, 48 decisions, 1008 transitions, 5 annual summaries")


if __name__=="__main__":
    report(Path(sys.argv[1]))
