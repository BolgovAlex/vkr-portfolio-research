"""Два сигнала США. preflight работает на архиве, audit повторяет доказательства без поиска"""
import argparse
import csv
from decimal import Decimal
from fractions import Fraction as F
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
R22 = HQ/"r22"
MARKET = HQ/"r21/market"
FIRST, JAN, END = "2019-12-31","2020-01-31","2020-02-03"
DAYS = {FIRST:"2020-01-02",JAN:END}
BOOKS = "HBM"
BASE = "5a955206ba601a0da34e2921781e3841cddefc82"
H = Path("research/hq_reviews")
sys.path.insert(0,str(R22))
import packets

THREADS = ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS","VECLIB_MAXIMUM_THREADS","BLIS_NUM_THREADS")
CODE = {
    H/"r20/results/sol_1":"run",H/"r20/results/sol_2":"run",
    H/"r21":"postings",H/"r21/results/sol_2":"run",H/"r21/results/sol_1":"run scenarios",
    H/"r22":"packets",H/"r22/results/astra":"common scenarios proof search verify run",
    H/"r22/results/sol_1":"proof search verify run",H/"r22/results/sol_2":"run packet_gate",
    H/"r22/results/terra_a":"run packets r21_core",H/"r22/results/terra_b":"run",
    Path("research/mop_dynamic_policy/markowitz_kkt_n3"):"certificate"}
ARCHIVE = R22/"results/sol_2/output"


def require(ok,*info):
    if not ok:
        raise ValueError(info)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src,strict=True))


def write(path,rows):
    with path.open("x",encoding="utf-8",newline="") as out:
        w = csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path,data):
    with path.open("x",encoding="utf-8") as out:
        json.dump(data,out,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))
        out.write("\n")


def pins():
    paths = [root/(name+".py") for root,names in CODE.items() for name in names.split()]
    paths += [H/"r20/prefix/calendar.csv",H/"r22/kit.csv"]
    paths += [H/"r21/market"/day/file for day in DAYS for file in ("forecast.json","marks.csv","closes.csv","events.csv")]
    return [dict(path=p.as_posix(),sha256=sha(ROOT/p)) for p in sorted(paths)]


def environment():
    import numpy,scipy
    return dict(python=platform.python_version(),os=platform.mac_ver()[0],arch=platform.machine(),
                numpy=numpy.__version__,scipy=scipy.__version__,implementation=platform.python_implementation(),
                binaries={lib:sha(Path(path)) for lib,path in {
                    "python":sys.executable,"numpy":numpy._core._multiarray_umath.__file__,
                    "scipy":scipy.optimize._slsqplib.__file__}.items()})


def startup(work):
    require(pins()==read(HERE/"source_lock.csv"),"source version")
    for folder,names in CODE.items():
        dest = work/folder
        dest.mkdir(parents=True,exist_ok=True)
        for name in names.split():
            shutil.copyfile(ROOT/folder/(name+".py"),dest/(name+".py"))
    return work/H


def call(script,*args,scientific=False):
    args = [sys.executable,"-I",*([] if scientific else ["-S"]),"-B",script,*args]
    p = subprocess.run(args,cwd=script.parent,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    require(p.returncode==0,script.parent.name,script.name,p.returncode,p.stdout[-1200:])


def reprice(text,shift):
    # Нулевой проход использует отдельное преобразование на точных десятичных данных
    value = Decimal(text)
    result = value*(Decimal(1)+Decimal(shift)/10000)
    require(F(result)==F(value)*(1+F(shift,10000)),"price precision")
    return format(result,"f")


def dates(day,file,zero):
    data = read(MARKET/day/file)
    if zero:
        for r in data:
            for field in ("mark_usd","close_usd"):
                if field in r:
                    r[field] = reprice(r[field],0)
    return data


def initial(zero):
    marks = dates(FIRST,"marks.csv",zero)
    balances = [dict(model=m,signal=FIRST,nav_usd="100000",settled_usd="100000",
                     unsettled_usd="0",rights_usd="0") for m in BOOKS]
    holdings = [dict(model=m,signal=FIRST,security_id=r["security_id"],held_shares="0",mark_usd=r["mark_usd"])
                for m in BOOKS for r in marks if r["active"]=="1"]
    return balances,holdings


def decision_input(folder,m,day,balances,held,zero,archive):
    folder.mkdir()
    role = "sol_1" if m=="M" else "astra"
    state = [r for r in balances if (r["model"],r["signal"])==(m,day)]
    items = [r for r in held if (r["model"],r["signal"])==(m,day)]
    require(len(state)==1 and items,m,day)
    write(folder/"state.csv",state)
    write(folder/"holdings.csv",items)
    marks = dates(day,"marks.csv",zero)
    if m=="M":
        for mark in marks:
            del mark["next_session"]
    write(folder/"marks.csv",marks)
    doc = json.loads((MARKET/day/"forecast.json").read_text())
    source = "boosted_market" if m=="B" else "history"
    doc["forecasts"] = {source:doc["forecasts"][source]}
    save(folder/"forecast.json",doc)
    headers = {folder.name+"/"+f.name:sha(f) for f in folder.iterdir()}
    lock = {r["file"]:r["sha256"] for r in read(R22/"kit.csv") if r["role"]==role}
    for path,value in headers.items():
        if archive or day==FIRST or path.endswith(("marks.csv","forecast.json")):
            require(lock[path]==value,"frozen input",path)
    return role,headers


def solve(h,work,dest,kind,m,day,balances,held,zero,trace):
    label = m+"_"+day
    folder = work/label
    role,headers = decision_input(folder,m,day,balances,held,zero,kind=="preflight")
    scripts = h/"r22/results"/role
    out = dest/"decisions"/label
    out.parent.mkdir(exist_ok=True)
    if role=="astra":
        old = scripts/"inputs.json"
        if old.exists():
            old.unlink()
        save(old,dict(kit_sha256=headers))
    trace("begin",label,headers)
    if kind=="launch":
        call(scripts/"run.py",folder,out,scientific=(m=="M"))
    else:
        if kind=="preflight":
            ref = R22/"results"/role/("output" if m=="M" else "first")/label
        else:
            ref = HERE/"pilot"/dest.name/"decisions"/label
        shutil.copytree(ref,out)
    call(scripts/"verify.py",folder,out)
    if m=="M":
        info = json.loads((out/"certificates.json").read_text())
        require(info["search_calls"]==4 and len(info["cases"])==4,label)
    else:
        info = json.loads((out/"status.json").read_text())
        require(info["searches"]==info["proofs"]==4,label)
    require(info["status"]=="PASS",label)
    require(headers=={label+"/"+f.name:sha(f) for f in folder.iterdir()},label,"input changed")
    trace("verified",label,headers)
    return read(out/"targets.csv")


def batch(h,folder,day,balances,positions,targets):
    source,output = folder/"submission",folder/"sent"
    source.mkdir()
    held = [r for r in positions if r["signal"]==day]
    balance = [dict(model=r["model"],signal=day,nav_usd=r["nav_usd"],settled_usd=r["settled_usd"])
               for r in balances if r["signal"]==day]
    write(source/"balances.csv",balance)
    write(source/"instruments.csv",held)
    write(source/"expected_targets.csv",targets)
    call(h/"r20/results/sol_1/run.py",source,output)
    key = ("model","signal","security_id")
    stock = packets.unique(held,key)
    aims = packets.unique(targets,key)
    sent = read(output/"expected_orders.csv")
    require(stock.keys()==aims.keys()==packets.unique(sent,key).keys(),"submission completeness")
    signals,orders = [],[]
    for s in sent:
        k = tuple(s[c] for c in key)
        pos,goal = stock[k],aims[k]
        amount,limit = s["published_control_sent_signed"],s["published_control_limit_usd"]
        signals.append(dict(**pos,rule=goal["rule_status"],target=goal["target_shares"],
                            raw=s["control_raw_signed"],sent=amount,limit_usd=limit))
        if int(amount):
            orders.append(dict(model=k[0],signal=day,execution=DAYS[day],security_id=k[2],
                               held_at_signal=pos["held_shares"],signed_order=amount,
                               signal_mark_usd=pos["mark_usd"],order_limit_usd=limit))
    return signals,orders


def settle(h,folder,dest,end,orders,held,zero):
    dest.mkdir()
    roles = h/"r22/results"
    a,b,c = [folder/k for k in ("execution","rights","account")]
    sessions = [r for r in read(HQ/"r20/prefix/calendar.csv") if r["date"]<=end]
    days = [d for d in DAYS if d<end]
    groups = [dict(model=m,signal=d,execution=DAYS[d]) for d in days for m in BOOKS]
    # Опись формируется из расписания и подач до чтения цен сделок
    sealed = packets.seal(groups,orders)
    write(dest/"packets.csv",sealed)
    write(dest/"orders.csv",orders)
    for p in (a,b,c):
        p.mkdir()
        write(p/"calendar.csv",sessions)
        for file in ("packets.csv","orders.csv"):
            shutil.copyfile(dest/file,p/file)
    write(a/"holdings.csv",[r for r in held if r["signal"] in days])
    for day in days:
        for p in (a,b):
            (p/"market"/day).mkdir(parents=True)
        write(a/"market"/day/"marks.csv",dates(day,"marks.csv",zero))
        write(a/"market"/day/"closes.csv",[r for r in dates(day,"closes.csv",zero) if r["date"]==DAYS[day]])
        shutil.copyfile(MARKET/day/"events.csv",b/"market"/day/"events.csv")
    call(roles/"terra_a/run.py",a,folder/"deals")
    fills = read(folder/"deals/fills.csv")
    fees = read(folder/"deals/expected_cost.csv")
    packets.verify(sealed,orders,fills=fills,expected_cost=fees)
    lookup = packets.unique(fees)
    write(dest/"fills.csv",[dict(**r,commission_usd=lookup[k]["commission_usd"])
                            for k,r in packets.unique(fills).items()])
    for p in (b,c):
        shutil.copyfile(folder/"deals/fills.csv",p/"fills.csv")
    shutil.copyfile(folder/"deals/expected_cost.csv",c/"expected_cost.csv")
    call(roles/"terra_b/run.py",b,folder/"rights_out")
    for p in (c,dest):
        shutil.copyfile(folder/"rights_out/events.csv",p/"events.csv")
    write(c/"marks.csv",[r for d in DAYS for r in dates(d,"marks.csv",zero)])
    write(c/"closes.csv",[r for d in days for r in dates(d,"closes.csv",zero)])
    write(c/"planned_dates.csv",[dict(origin=r["date"],security_id=r["security_id"],
          scheduled_date=r["scheduled_date"]) for d in days for r in read(MARKET/d/"events.csv")])
    call(roles/"sol_2/run.py",c,folder/"ledger")
    for name in ("expected_daily","state","holdings","packet_checks","planned_open_rights","open_rights"):
        shutil.copyfile(folder/"ledger"/(name+".csv"),dest/(name+".csv"))
    daily = read(dest/"expected_daily.csv")
    expected = {(m,r["date"]) for m in BOOKS for r in sessions}
    require(len(daily)==len(expected) and {(r["book"],r["date"]) for r in daily}==expected,"daily keys")
    for r in daily:
        require(sum(F(r[f"archive_{f}_usd"]) for f in ("settled","unsettled","rights","equity"))==
                F(r["archive_nav_usd"]),"NAV",r["book"],r["date"])
    return read(dest/"state.csv"),read(dest/"holdings.csv")


def overlap(path):
    for file,date in (("expected_daily","date"),("orders","execution"),("packets","execution"),
                      ("fills","execution"),("events","date"),("packet_checks","execution")):
        old,new = [read(path/p/(file+".csv")) for p in ("prefix","full")]
        require(old==[r for r in new if r[date]<=JAN],"prefix",file)
    for file in ("state","holdings","planned_open_rights"):
        require(sha(path/"prefix"/(file+".csv"))==sha(path/"full"/(file+".csv")),"state",file)


def trip(dest,kind,zero):
    dest.mkdir()
    def trace(event,label,headers):
        with (dest/"journal.jsonl").open("a",encoding="utf-8") as out:
            print(json.dumps(dict(event=event,label=label,inputs=headers),sort_keys=True),file=out)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        h = startup(work)
        balances,held = initial(zero)
        submitted,signals = [],[]
        for day in DAYS:
            folder = work/day
            folder.mkdir()
            targets = []
            for m in BOOKS:
                targets.extend(solve(h,work,dest,kind,m,day,balances,held,zero,trace))
            decisions,orders = batch(h,folder,day,balances,held,targets)
            signals.extend(decisions)
            if kind=="preflight":
                orders = [r for r in read(HQ/"r20/prefix/archive_orders.csv") if r["signal"]==day]
            submitted.extend(orders)
            stage,end = ("prefix",JAN) if day==FIRST else ("full",END)
            new,pos = settle(h,folder,dest/stage,end,submitted,held,zero)
            if kind=="preflight":
                for src in (ARCHIVE/stage).glob("*.csv"):
                    require(sha(src)==sha(dest/stage/src.name),"archive",stage,src.name)
            require(balances==[r for r in new if r["signal"]<=day] and
                    held==[r for r in pos if r["signal"]<=day],"own state",day)
            balances,held = new,pos
        overlap(dest)
        for m in BOOKS:
            p = dest/m
            p.mkdir()
            for name,key,rows in (("signals","model",signals),("submitted","model",submitted),
                    ("fills","model",read(dest/"full/fills.csv")),("daily","book",read(dest/"full/expected_daily.csv"))):
                write(p/(name+".csv"),[r for r in rows if r[key]==m])


def preflight():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)/"archive"
        trip(dest,"preflight",False)
        require(len(read(dest/"full/orders.csv"))==67,"archive volume")
        print("PASS archive only 6 proofs x4, 67 outcomes, 66+69 valuations, no search")


def same(left,right):
    def manifest(root):
        return {p.relative_to(root).as_posix():sha(p) for p in root.rglob("*") if p.is_file()}
    a,b = manifest(left),manifest(right)
    require(a and a.keys()==b.keys(),"coverage",sorted(a.keys()^b.keys())[:1])
    for key in sorted(a):
        require(a[key]==b[key],"mismatch",key,a[key],b[key])


def compare(output):
    rows = []
    a,b = output/"nominal",output/"zero"
    for m in BOOKS:
        for name in ("signals","submitted","fills","daily"):
            left,right = [p/m/(name+".csv") for p in (a,b)]
            require(left.read_bytes()==right.read_bytes(),"zero",m,name)
            rows.append(dict(model=m,file=name+".csv",rows=len(read(left)),
                             nominal_sha256=sha(left),zero_sha256=sha(right)))
    same(a,b)
    write(output/"manifest.csv",rows)
    save(output/"result.json",dict(status="PASS",decisions=12,kelly=32,markowitz=16,hashes=len(rows)))


def check_lock():
    receipt = json.loads((HERE/"GATE.json").read_text())
    require(receipt["decision"]=="ONE_SHORT_ATTEMPT" and receipt["limit"]==12,"no admission")
    for name in ("PLAN.md","pilot.py","environment.json","source_lock.csv"):
        require(sha(HERE/name)==receipt["sha256"][name],"version",name)
    require(pins()==read(HERE/"source_lock.csv"),"source lock")
    return receipt


def launch():
    def git(*args):
        return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()
    receipt = check_lock()
    require(not git("status","--porcelain") and not (HERE/"pilot").exists(),"not a fresh release")
    require(git("rev-parse","HEAD^")==receipt["reviewed"] and
            git("rev-parse","HEAD")==git("rev-parse","refs/remotes/origin/draft/hq-us-r25") and
            git("branch","--show-current")=="draft/hq-us-r25","release")
    require(environment()==json.loads((HERE/"environment.json").read_text()),"runtime")
    output = HERE/"pilot"
    output.mkdir()
    try:
        for mode in ("nominal","zero"):
            trip(output/mode,"launch",mode=="zero")
        compare(output)
    except Exception as exc:
        save(output/"stop.json",dict(status="STOP",failure=type(exc).__name__,reason=str(exc)))
        raise
    print("PASS nominal and zero, decisions 12, 32+16 searches, 12/12 files")


def audit():
    check_lock()
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp)
        for mode in ("nominal","zero"):
            trip(output/mode,"audit",mode=="zero")
        compare(output)
        same(output,HERE/"pilot")
    print("PASS proofs + complete ledger replay, 12/12 files, no search")


if __name__=="__main__":
    for key in THREADS:
        os.environ[key] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("preflight","audit","launch"))
    args = parser.parse_args()
    {"preflight":preflight,"launch":launch,"audit":audit}[args.mode]()
