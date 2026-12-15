"""Rebuild the expected B8 contract directly from the July parent files."""
import argparse
import importlib
import json
import math
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import file_digest, sha256
from pathlib import Path
from subprocess import check_output

AREA = Path("research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution")
STAGE = ".".join(AREA.parts)
CORE = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
REPORT = "7a6e1c5ded2d37e1f98d1b4fd7dcd1352c9cca23"
C4 = "61bb578290e324c74a4fb951ba0569edd0b8dd5b"
SOURCE = "b3fdca19974a14f597045a782983e9195e5336a74b42f8614586e73d85b71de0"
PREVIOUS_PIN = "a05207a1ba3d30c18954b80eb5893b5cfaea9ae709e57c48cf01635a6f49d95a"
PREVIOUS_CONTRACT = "b89a9dfe4f52c61d4dd71d32d225e3e7ed9e014fd5ab0871fccae77815312778"
CANON = "e030937c0917296990d9518c9caddd21e4fcd914f0cc5064d508e72111397ec8"
H2 = "622a3ecdf8d1a218a3b41624b5952fd94f5e6568ba1d59a6ec4774a62fd35447"
FEE_RATIO = Fraction(10003,10000)

def require(condition, label):
    if not condition:
        raise ValueError(label)

def parse(path):
    return json.loads(path.read_bytes())

def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()

def checksum(repo, rev, path):
    return check_output(("git", "-C", str(repo), "show", f"{rev}:{path}"))

def jbytes(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("ascii")

def load_inputs(args):
    for directory, expected in ((args.core, CORE), (args.report, REPORT), (args.c4, C4)):
        require(check_output(("git","-C", str(directory),"rev-parse","HEAD")).decode().strip() == expected, "wrong revision")
    c3x = AREA / "j2/c4/c3_x"
    for filename, digest in (("machine_gate.json",SOURCE),("expected-contract-receipt.json",PREVIOUS_PIN)):
        file = args.c4 / c3x / filename
        require(file_sha(file) == digest and file.read_bytes() == checksum(args.c4,C4,c3x / filename), filename)
    prior = parse(args.c4 / c3x / "machine_gate.json")
    require(prior["contract_sha256"] == PREVIOUS_CONTRACT and prior["canonical_sha256"] == CANON, "parent contract")
    pinpath = AREA / "j2/c3/evidence/freeze-sha256.json"
    files = json.loads(checksum(args.report,REPORT,pinpath))["files_sha256"]
    frozen = args.c3 / "frozen"
    require(files["candidates.jsonl"] == CANON, "original canonical SHA")
    for name,value in files.items():
        require(file_sha(frozen / name) == value, f"original {name}")
    h2 = args.c3 / "h2/result.json"
    require(file_sha(h2) == H2, "original H2 SHA")
    return frozen, parse(h2), files

def coefficients(args,frozen,h2):
    from threadpoolctl import threadpool_limits

    modules = {}
    for symbol in ("review","planning","reproduce","h2.run","h2.study"):
        module = importlib.import_module(f"{STAGE}.{symbol}")
        path = AREA.joinpath(*symbol.split(".")).with_suffix(".py")
        require(Path(module.__file__).resolve() == (args.core/path).resolve(), f"import {symbol}")
        require(Path(module.__file__).read_bytes() == checksum(args.core,CORE,path), f"core bytes {symbol}")
        modules[symbol] = module
    modules["reproduce"].check_inputs()
    settings = parse(frozen/"second-decision.json")
    common = parse(frozen/"common-book.json")
    with modules["h2.run"].replay_dependencies("p19-mode1-base"), threadpool_limits(1), localcontext() as money:
        money.prec = 40
        book, signal = modules["review"].load_signal(frozen,settings,common)
        require(not book.tape and str(signal.day) == "2021-07-30", "cutoff")
        universe, history, law, *_ = book.design_at(signal.day)
        native, ordinary = book.standard(signal, first=False)
        limits = {name: (qty,lim) for name,qty,lim in native[1] if qty>0}
        ids = sorted(limits)
        std = {name: qty for name,qty,lim in ordinary.orders if qty>0}
        max_dollars = max(signal.prices[name]*qty for name,qty in std.items())
        marks = [int(signal.prices[name]*100) for name in ids]
        require(all(signal.prices[name]*100==mark for name,mark in zip(ids,marks)), "exact cents")
        caps = [min(int(limits[name][0]), int(max_dollars//signal.prices[name])) for name in ids]
        reserve = [Fraction(limits[name][1])*FEE_RATIO for name in ids]
        small = set(sorted(ids,key=lambda n:(signal.prices[n]*limits[n][0],n))[:len(ids)//2])
        from importlib import import_module
        Buy = import_module(STAGE+".selection").Buy
        buys = tuple(Buy(n,p,limits[n][1],int(n not in small),cap,int(std.get(n,0))) for n,p,cap in zip(ids,marks,caps))
        columns = [universe.index(name) for name in ids]
        j,f, _ = modules["planning"].forecasts(history[:,columns], law[:,columns], buys)
        stats,_ = modules["h2.study"].forecast(history[:,columns],law[:,columns],buys)
        h = tuple(stats.H)
        methods = {"F":tuple(f.net),"H":h,"J":tuple(j.net)}
        require(ids == h2["ids"] and len(ids) == 27, "ID order")
        for role,net in methods.items():
            require(
                [float(val).hex() for val in net]==[float(h2["forecast_by_id"][name][role]).hex() for name in ids],
                "regenerate H2 "+role,
            )
    ordinary_lots = [int(std.get(name,0)) for name in ids]
    frozen_s = {name:int(qty) for name,qty,lim in settings["orders"]["S"] if int(qty)>0}
    require([frozen_s.get(name,0) for name in ids]==ordinary_lots and set(frozen_s)<=set(ids), "independent S")
    targets={}
    for role in ("F","J"):
        submitted={name:int(qty) for name,qty,lim in settings["orders"][role] if int(qty)>0}
        item=settings["selection"]["packages"][role]
        targets[role]=tuple(submitted.get(name,0) for name in ids)
        require(list(targets[role])==h2["winners"][role]["lots"]==[item["buy_lots"][name] for name in ids], "F/J identity")
    return ids,marks,caps,reserve,ordinary_lots,methods,targets,Fraction(signal.cash),settings

def read_journal(frozen, ids, marks, caps, res, res_units, ordinary, cash):
    counters=Counter()
    controls={}
    eligible=[]
    cash_int=cash*res_units
    with (frozen / "candidates.jsonl").open("rb") as source:
        require(json.loads(next(source)) == ["j2-candidates-v1",ids], "journal header")
        for raw in source:
            total, dollar, q, funded, m, stage = json.loads(raw)
            q=tuple(q)
            require(
                len(q)==len(ids) and all(0<=a<=cap and type(a) is int for a,cap in zip(q,caps)),
                "q cap",
            )
            units=sum(a*price for a,price in zip(q,res))
            require(
                total==sum(a*price for a,price in zip(q,marks)) and units==Fraction(dollar)*res_units
                and funded==(units<=cash_int), "independent nominal/reserve/funding",
            )
            key=total,units
            if funded:
                rank=(sum(abs(a-b)*mm for a,b,mm in zip(q,ordinary,marks)),q)
                previous=controls.get(key)
                if previous is None or rank<previous:
                    controls[key]=rank
            counters[stage]+=1
            if stage=="variance_pass":
                require(funded, "filtered funding")
                m=tuple(m)
                require(len(m)==len(ids) and q!=m, "M shape")
                eligible.append(((-total,units,q),m))
    require(sum(counters.values())==788352 and len(eligible)==472804, "eligible completeness")
    eligible.sort(reverse=True)
    require(all(before[0]>after[0] for before,after in zip(eligible,eligible[1:])), "key uniqueness")
    for (neg_total,units,q),m in eligible:
        require(controls[-neg_total,units][1]==m,"M not closest in complete funded bucket")
    return eligible,counters,len(controls)

def build(args):
    frozen,h2,pins=load_inputs(args)
    ids,marks,caps,reserve,ordinary,means,targets,cash,settings=coefficients(args,frozen,h2)
    res_unit=math.lcm(*(x.denominator for x in reserve))
    reserves=[int(x*res_unit) for x in reserve]
    rows,counters,groups=read_journal(frozen,ids,marks,caps,reserves,res_unit,ordinary,cash)
    values=tuple(means.values())
    positive=[0,0,0]
    ranks={}
    rowhash=sha256()
    size=0
    with (args.out/"rows.independent.jsonl").open("xb") as dst:
        for i, ((_,_,q),m) in enumerate(rows):
            rank=len(rows)-1-i
            for role,target in targets.items():
                if q==target:
                    require(role not in ranks, "repeated winner")
                    require(list(m)==h2["winners"][role]["matched_lots"], "winner own M")
                    ranks[role]=rank
            deltas=[(k,a-b) for k,(a,b) in enumerate(zip(q,m)) if a!=b]
            for j,vec in enumerate(values):
                parts=[diff*vec[k] for k,diff in deltas]
                worst=math.fsum(parts)-max(0.,max(parts,default=0.))
                positive[j]+=int(worst>1e-9)
            line=jbytes((q,m))+b"\n"
            dst.write(line)
            rowhash.update(line)
            size+=len(line)
    require(tuple(means)==("F","H","J") and positive==[409,345,638], "parent counts")
    require(set(ranks)==set(targets),"endpoint mapped")
    common={
        "format":"P37-B8-v1","complete":True,"stage":"variance_pass","order":"worst-first",
        "source_sha256":SOURCE,"count":len(rows),"bytes":size,"rows_sha256":rowhash.hexdigest(),
        "ids":ids,"S":ordinary,"caps":caps,"marks":marks,"reserves":reserves,
        "reserve_unit":res_unit,"J_rank":ranks["J"],"F_rank":ranks["F"],
    }
    receipt={
        "input_sha256":pins,"h2_sha256":H2,"c3_x_contract_sha256":PREVIOUS_CONTRACT,
        "c3_x_receipt_sha256":SOURCE,"ranks":ranks,"rows_sha256":rowhash.hexdigest(),
        "rows_bytes":size,"count":len(rows),"groups_funded":groups,"source_rows":dict(counters),
        "machine_positive":dict(zip(means,positive)),"thresholds":{},
    }
    h,j=[[Fraction.from_float(float(v)) for v in means[role]] for role in ("H","J")]
    for mode,e in (("decimal",Fraction(1,10**9)),("binary64",Fraction.from_float(1e-9))):
        unit=math.lcm(*(v.denominator for v in [*h,*j,e]))
        payload=jbytes(dict(common,threshold=mode,unit=unit,e=int(e*unit),H=[int(x*unit) for x in h],J=[int(x*unit) for x in j]))
        (args.out/(mode+".independent.json")).write_bytes(payload)
        receipt["thresholds"][mode]=sha256(payload).hexdigest()
    (args.out/"trusted-hashes.json").write_bytes(jbytes(receipt))
    print(jbytes({key:receipt[key] for key in ("ranks","rows_sha256","rows_bytes","count","groups_funded","source_rows","machine_positive","thresholds")}).decode())

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    for name in ("core","report","c4","c3","out"):
        cli.add_argument(name,type=Path)
    build(cli.parse_args())
