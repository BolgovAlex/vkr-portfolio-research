"""Independent check of published N3 certificates and guards; no solver or trading engine."""
from collections import Counter
import csv
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

N3 = "research/mop_dynamic_policy/markowitz_kkt_n3"
DAY = "2020-01-31"
FEE, CAP, NAME = F(3, 10_000), F(4, 5), F(1, 10)


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def full_rank(matrix):
    # Covariance is positive definite iff scenario row differences span the support
    a = [[x-y for x, y in zip(row, matrix[0], strict=True)] for row in matrix[1:]]
    n = len(matrix[0])
    for col in range(n):
        pivot = next((i for i in range(col, len(a)) if a[i][col]), None)
        assert pivot is not None, "Centered scenarios do not span the support"
        a[col], a[pivot] = a[pivot], a[col]
        row = a[col]
        for j in range(col+1, len(a)):
            if a[j][col]:
                coefficient = a[j][col] / row[col]
                a[j][col:] = [x-coefficient*y for x,y in zip(a[j][col:], row[col:], strict=True)]
    return n


def packet(case, lots):
    held, marks = case["held"], case["marks"]
    emitted = {}
    for key, lot in lots.items():
        qty = D(lot) - held.get(key, D(0))
        if qty:
            p = marks[key]
            limit = (p*(1-case["band"] if qty < 0 else 1+case["band"])).quantize(
                D(".01"), rounding=ROUND_CEILING if qty < 0 else ROUND_FLOOR)
            emitted[key] = qty, limit
    reserve = sum(q*p*(1+case["fee"]) for q,p in emitted.values() if q > 0)
    scale = min(D(1), case["cash"]/reserve) if reserve else D(1)
    reduced = ((k, q if q < 0 else D(int(q*scale)), p) for k,(q,p) in emitted.items())
    return {k:(q,p) for k,q,p in reduced if q}, reserve


def check_combination(case, matrix, proof, rep):
    assert proof["status"] == "CERTIFIED" and not proof["errors"]
    universe = tuple(case["universe"])
    held, marks, nav = case["held"], case["marks"], case["nav"]
    keys = held.keys() | set(universe)
    exact = {k:F(held.get(k, 0))*F(marks[k])/F(nav) for k in keys}
    input_weights = exact if rep == "exact" else {k:F(float(w)) for k,w in exact.items()}
    old = {k:F(v["current"]) for k,v in proof["positions"].items()}
    assert old == input_weights and set(old) == keys
    w = {k:F(v["weight"]) for k,v in proof["positions"].items()}
    outside = keys-set(universe)
    assert all(w[k] == 0 for k in outside)
    forced = sum(old[k] for k in outside)
    turnover = sum(abs(w[k]-old[k]) for k in keys)
    capital = 1-FEE*turnover
    assert capital > 0 and forced == F(proof["exit_turnover"])
    assert turnover == F(proof["turnover"]) and capital == F(proof["capital"])
    total_slack = CAP*capital - sum(w.values())
    lam = F(proof["risk_multiplier"])
    assert total_slack == F(proof["total_slack"]) >= 0 and lam >= 0 and lam*total_slack == 0
    beta = {k:F(proof["positions"][k]["name_multiplier"]) for k in universe}
    width = FEE*(1+CAP*lam+NAME*sum(beta.values()))
    assert width == F(proof["half_width"]) > 0
    weighted = [sum(w[k]*x for k,x in zip(universe,row,strict=True)) for row in matrix]
    mean_weighted = sum(weighted)/60
    gross_min = capital + min(weighted)
    assert gross_min == F(proof["gross_min"]) >= F(1,10**9)
    margins = {}
    for k,data in proof["positions"].items():
        if k in outside:
            assert data["classification"] == "exit" and F(data["exit_turnover"]) == old[k]
    for k, column in zip(universe, zip(*matrix,strict=True), strict=True):
        data = proof["positions"][k]
        slack = NAME*capital - w[k]
        alpha = F(data["lower_multiplier"]) if data["lower_multiplier"] is not None else F(0)
        sub = F(data["subgradient"])
        assert min(slack, beta[k], alpha, w[k]) >= 0 and beta[k]*slack == alpha*w[k] == 0
        assert slack == F(data["upper_slack"])
        direction = w[k]-old[k]
        assert sub == (1 if direction > 0 else -1) if direction else abs(sub) <= 1
        # Independently compute covariance action without the published covariance matrix
        g = sum(x*(1-3*(z-mean_weighted)) for x,z in zip(column,weighted,strict=True))/60
        residual = g-lam-beta[k]
        assert g == F(data["gradient"]) and residual == F(data["residual"]) == width*sub-alpha
        if w[k] == 0:
            assert data["classification"] == "zero"
        elif not direction:
            assert F(data["hold_slack_left"]) == width+residual
            assert F(data["hold_slack_right"]) == width-residual
            margin = width-abs(residual)
            assert F(data["hold_slack"]) == margin >= 0
            assert data["classification"] == ("hold_interior" if margin else "hold_boundary")
            if margin:
                margins[k] = margin
        else:
            assert data["classification"] == ("buy" if direction > 0 else "sell")
    return w, margins


def check_row(row, prefix, key, lots, orders, case):
    assert int(row[prefix+"_target_lots"]) == lots[key]
    assert D(row[prefix+"_raw_signed"]) == D(lots[key])-case["held"].get(key,D(0))
    qty, price = orders.get(key,(D(0),""))
    assert D(row[prefix+"_submission"]) == qty
    assert (D(row[prefix+"_limit"]) if row[prefix+"_limit"] else "") == price


def negative_controls(root, author, cases, certs):
    case = next(c for c in cases if c["day"] == DAY)
    k = next(iter(case["held"]))
    wrong = case["marks"][k] + D(".01")
    with localcontext(author["CTX"]):
        author["check_state"](case | {"reference_marks":case["reference_marks"] | {k:wrong}})
        try:
            author["check_state"](case | {"marks":case["marks"] | {k:wrong},
                                         "holding_marks":case["holding_marks"] | {k:wrong}})
        except ValueError as exc:
            assert "conserve NAV" in str(exc)
        else:
            raise AssertionError("Wrong holding price accepted")

    names=case["universe"]
    face=author["candidate"](case, F(1,10**9))
    january=certs[DAY]["combinations"]["separate/exact"]
    c=runpy.run_path(str(root/N3/"certificate.py"))
    no_exit={k:w for k,w in case["current_weights"]["exact"].items() if k in names}
    weights={k:F(x["weight"]) for k,x in january["positions"].items()}
    b={k:F(january["positions"][k]["name_multiplier"]) for k in names}
    law=c["moments"](case["matrices"]["separate"], names)
    a=c["check"](names,no_exit,face,law,weights,F(january["risk_multiplier"]),b)
    assert a["status"]=="UNKNOWN" and "risky_complementarity" in {e["check"] for e in a["errors"]}

    for eps in (F(0),F(1,10**6)):
        law=c["moments"]([[F(1018,10000)+eps],[F(-982,10000)+eps]]*30, ["A"])
        f=c["Face"]({"A":"hold"},False,F(1),{})
        a=c["certify"](["A"],{"A":F(1,20)},f,law,c["covariance_pivots"](law[2]))
        assert a["positions"]["A"]["hold_slack"] == -eps
        assert a["positions"]["A"]["classification"] == ("hold_invalid" if eps else "hold_boundary")
        assert a["status"] == ("UNKNOWN" if eps else "CERTIFIED")

    source=root/"research/mop_dynamic_policy/nominal_backtest/result.json"
    old=Path.open
    def edited(path,*a,**kw):
        if path==source:
            with old(path,*a,**kw) as file:
                return io.BytesIO(file.read()+b" ")
        return old(path,*a,**kw)
    with patch.object(Path,"open",edited):
        try:
            author["check_pins"](root,read(root/N3/"inputs.json"))
        except ValueError as exc:
            assert "SHA-256 mismatch" in str(exc)
        else:
            raise AssertionError("Changed source bytes accepted")
    print("Mutations: signal reference overridden, bad held price rejected, omitted exit rejected, endpoint exact, hash rejected")


def main():
    root=Path(sys.argv[1]).resolve()
    p=root/N3
    manifest=read(p/"inputs.json")
    for path,sha in manifest["files_sha256"].items():
        assert digest(root/path)==sha,path
    assert digest(p/"inputs.json")=="ce0f5b5b32bdb15c15e2986b83059ba48079367a33f909bcdadfcdbd82601f53"
    r=p/"results"
    receipt=read(r/"receipt.json")
    for path,sha in receipt["output_sha256"].items():
        assert digest(r/path)==sha,path
    certs=read(r/"certificates.json")
    lot_rows={(v["signal"], v["interpolation"], v["current_representation"], v["security_id"]):v
              for v in rows(r/"lots.csv")}
    near=rows(r/"r15_near.csv")
    hq={(v["signal"],v["security_id"]) for v in rows(root/"research/hq_reviews/r15/lots.csv")
        if v["series"]=="markowitz_standard"}
    assert len(hq)==25 and len(near)==100
    assert {(v["signal"],v["security_id"]) for v in near}==hq
    assert all(v["classification"]=="hold_interior" for v in near)
    state_rows={v["signal"]:v for v in rows(r/"states.csv")}
    result_rows={(v["signal"],v["interpolation"],v["current_representation"]):v for v in rows(r/"cases.csv")}
    stability={(v["signal"],v["security_id"]):v for v in rows(r/"stability.csv")}
    author=runpy.run_path(str(p/"run.py"))
    cases=author["load"](root)
    assert len(cases)==len(state_rows)==12 and len(certs)==12 and len(result_rows)==48 and len(lot_rows)==904
    found_hold=[]; statuses=Counter(); dates=[]
    with localcontext(author["CTX"]):
        for case in cases:
            day=case["day"]
            recorded=certs[day]
            assert D(state_rows[day]["nav_usd"])==D(recorded["nav"])==case["nav"]
            assert D(state_rows[day]["settled_cash_usd"])==D(recorded["cash"])==case["cash"]
            ids=case["targets"].keys()
            target_values={}
            nav, marks=case["nav"],case["marks"]
            archived_lots={k:int(nav*w/marks[k]) for k,w in case["targets"].items()}
            archived, reserved=packet(case,archived_lots)
            assert archived=={k:(q,limit) for k,q,limit in case["submitted"]}
            assert reserved==D(state_rows[day]["archive_buy_reserve_usd"])
            for interp in ("separate","once"):
                matrix=[list(map(F,row)) for row in case["matrices"][interp]]
                rank=full_rank(matrix)
                assert rank==16
                for rep in ("exact","binary64"):
                    combo=f"{interp}/{rep}"
                    proof=recorded["combinations"][combo]
                    w,margins=check_combination(case,matrix,proof,rep)
                    found_hold.extend((v,day,combo,k) for k,v in margins.items())
                    rational={k:int(F(nav)*x/F(marks[k])) for k,x in w.items()}
                    nearest={k:int(nav*D(str(float(x)))/marks[k]) for k,x in w.items()}
                    target_values[interp,rep]=rational
                    e,er=packet(case,rational)
                    n,nr=packet(case,nearest)
                    rc=result_rows[day,interp,rep]
                    assert rc["status"]=="CERTIFIED" and rc["positive_covariance_pivots"]=="16"
                    assert e.keys()<=ids and n.keys()<=ids
                    assert D(rc["exact_buy_reserve"])==er and D(rc["nearest_buy_reserve"])==nr
                    assert int(rc["exact_differing_submitted_rows"])==sum(e.get(k)!=archived.get(k) for k in set(e)|set(archived))
                    assert int(rc["nearest_differing_submitted_rows"])==sum(n.get(k)!=archived.get(k) for k in set(n)|set(archived))
                    for key in ids:
                        l=lot_rows[day,interp,rep,key]
                        assert l["classification"]==proof["positions"][key]["classification"]
                        assert F(l["exact_target_fraction"])==w[key]
                        assert D(l["effective_lot_mark_usd"])==marks[key]
                        check_row(l,"archive",key,archived_lots,archived,case)
                        check_row(l,"exact",key,rational,e,case)
                        check_row(l,"nearest",key,nearest,n,case)
            changes=0
            for key in ids:
                assert all(target_values["separate",rep][key]==target_values["once",rep][key]
                           for rep in ("exact","binary64"))
                values={target_values[interp,rep][key] for (interp,rep) in target_values}
                status="stable" if len(values)==1 else "input_dependent"
                changes+=int(len(values)!=1); statuses[status]+=1
                result=stability[day,key]
                assert result["exact_target_lot_status"]==status
                assert {int(x) for x in result["exact_target_lots_seen"].split("|")}==values
            if not changes:
                dates.append(day)
    assert statuses==receipt["position_stability"]=={"stable":213,"input_dependent":13}
    assert dates==["2019-12-31","2020-06-30","2020-07-31"]
    margin=min(found_hold)
    reported=receipt["smallest_positive_hold_margin"]
    assert margin==(F(reported["exact_slack"]),reported["signal"],reported["interpolation_and_representation"],reported["security_id"])
    print("KKT independently checked: 12 states / 48 combinations / 24 full-rank centered laws / 904 position rows")
    print("Holdings at R15 boundary: 25 / 25 interior, all four representations")
    print("Smallest margin: {:.15g}, {} {} {}".format(float(margin[0]),*margin[1:]))
    print("Lots across four variants: 213 stable / 13 input-dependent; three fully stable states",*dates)
    negative_controls(root,author,cases,certs)
    print("Solver calls 0; execution calls 0")


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run with checks enabled")
    main()
