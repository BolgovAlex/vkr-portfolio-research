from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from io import StringIO
from pathlib import Path
import csv
import hashlib
import json
import sys
from unittest.mock import patch

REV = "727361fafa4d591a7cccd5f6d6c50b38ee9994e1"
FROZEN_MANIFEST = "c1cdd0d79ab8a41ca28fb5b2412461a1954209fc62e1e245043da6429803a133"
HQ = "research/hq_reviews/r19"
M4 = "S09_M4/lots.csv"
N3 = "research/mop_dynamic_policy/markowitz_kkt_n3/results/lots.csv"
PACKETS = "research/hq_reviews/r17/packets.csv"
M2 = "S09_M2/boundary.json"
VARIANTS = (("separate", "exact"), ("separate", "binary64"), ("once", "exact"), ("once", "binary64"))
DATES = ("2019-12-31","2020-01-31","2020-02-28","2020-03-31","2020-04-30","2020-05-29",
         "2020-06-30","2020-07-31","2020-08-31","2020-09-30","2020-10-30","2020-11-30")
FEE = 1 + F(3, 10_000)


def records(data):
    return list(csv.DictReader(StringIO(data.decode())))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_pinned(root):
    raw_manifest = (root/HQ/"results/sol_1/manifest.json").read_bytes()
    assert sha(raw_manifest) == FROZEN_MANIFEST
    manifest = json.loads(raw_manifest)
    source_index = (root/HQ/"sources.csv").read_bytes()
    assert sha(source_index) == manifest["scope_sha256"][HQ+"/sources.csv"]
    pins = [r for r in records(source_index) if r["chat"] == "Sol 1"]
    assert len(pins) == len({r["path"] for r in pins}) == 7
    assert {r["revision"] for r in pins} == {REV}
    assert {r["path"]:r["sha256"] for r in pins} == manifest["files_sha256"]
    data = {}
    for r in pins:
        rel = r["path"]
        raw = (root/rel).read_bytes()
        assert sha(raw) == r["sha256"], rel
        data[rel] = raw
    return data


def q(s):
    v = F(s)
    assert v.denominator == 1, s
    return v.numerator


def maybe(s):
    return F(s) if s else None


def floor(x):
    return x.numerator // x.denominator


def quote(p, signed):
    if signed > 0:
        return F(floor(p * 105), 100)
    if signed < 0:
        return F(-floor(-p * 95), 100)
    return None


def key(r):
    return r["model"], r["signal"], r["security_id"]


def unique(rows, index):
    items = {index(r):r for r in rows}
    assert len(items) == len(rows)
    return items


def rule(held, hold, lots, lo=None, hi=None):
    if len(lots) != 4 or any(x is None for x in lots):
        return "UNKNOWN", None
    if hold and held > 0 and lots[0] == lots[2] == held:
        return "HOLD", held
    m = lots[0]
    if len(set(lots)) == 1 and (lo is None or m <= lo <= hi < m + 1):
        return "CELL", m
    return "UNKNOWN", None


def cash_interval(rows):
    # All rows are (unscaled buy, submitted buy, cent limit), sales excluded here.
    assert all(0 <= s <= b and p > 0 for b,s,p in rows)
    reserve = FEE * sum((b*p for b,s,p in rows), F(0))
    if not rows:
        return F(0), None
    if any(s == b for b,s,_ in rows):
        assert all(s == b for b,s,_ in rows)
        return reserve, None
    lo = max(F(s,b) for b,s,_ in rows)
    hi = min(F(s+1,b) for b,s,_ in rows)
    assert lo < hi <= 1
    return lo*reserve, hi*reserve


def intersect(a,b):
    upper = [x for x in (a[1],b[1]) if x is not None]
    lo = max(a[0],b[0])
    hi = min(upper) if upper else None
    assert hi is None or lo < hi, (a,b)
    return lo,hi


def synthetic():
    eps = F(1,10**70)
    assert rule(7,False,[6]*4,F(7)-eps,F(7)-eps) == ("CELL",6)
    assert rule(7,False,[6]*4,F(7)-eps,F(7)) == ("UNKNOWN",None)
    assert rule(7,False,[7]*4,F(7),F(7)+eps) == ("CELL",7)
    assert rule(7,True,[7,6,7,6],F(7)-eps,F(7)) == ("HOLD",7)
    assert rule(7,False,[7,6,7,6]) == ("UNKNOWN",None)
    assert rule(7,True,[7,6,7,None]) == ("UNKNOWN",None)
    assert rule(0,False,[0]*4,F(0),eps) == ("CELL",0)
    # Compatible buy fractions need not imply compatible cash across baskets.
    a = cash_interval([(4,2,F(10))])
    b = cash_interval([(4,2,F(100))])
    try:
        intersect(a,b)
    except AssertionError:
        pass
    else:
        raise AssertionError("individually valid buy scales did not share the same cash")


def check_controls(root):
    synthetic()
    src = root/PACKETS
    saved = Path.read_bytes
    def taint(p):
        blob = saved(p)
        return blob + b"\n" if p == src else blob
    with patch.object(Path,"read_bytes",taint):
        try:
            read_pinned(root)
        except AssertionError as e:
            assert str(e)==PACKETS, e
        else:
            raise AssertionError("altered packet bytes passed the input gate")


def compute(root):
    check_controls(root)
    files = read_pinned(root)
    panels = unique([r for r in records(files[PACKETS]) if r["rule"]=="archive"],key)
    controls = unique([r for r in records(files[PACKETS]) if r["rule"]=="hold"],key)
    kelly = unique(records(files[M4]),key)
    m_rows = defaultdict(dict)
    for r in records(files[N3]):
        k = ("M",r["signal"],r["security_id"])
        v = (r["interpolation"],r["current_representation"])
        assert v not in m_rows[k]
        m_rows[k][v] = r
    assert len(panels)==666 and len(kelly)==440 and len(m_rows)==226
    assert set(kelly).isdisjoint(m_rows) and set(kelly)|set(m_rows)==set(panels)
    assert set(controls)==set(m_rows)
    assert {(m,d) for m,d,_ in panels} == {(m,d) for m in "HBM" for d in DATES}
    nav = {}
    for k,variants in m_rows.items():
        assert set(variants)==set(VARIANTS)
        for v,r in variants.items():
            assert r["status"]=="CERTIFIED"
            if v[1]=="exact" and r["classification"]=="hold_interior":
                assert F(r["hold_slack"]) > 0
                candidate = q(r["held"])*F(r["effective_lot_mark_usd"])/F(r["exact_target_fraction"])
                assert nav.setdefault(k[1],candidate) == candidate
    boundary = json.loads(files[M2])
    jan = "2020-01-31"
    assert boundary["changes"]["submitted"]["first"]==jan
    assert F(boundary["common_NAV_USD"]) == nav[jan]

    report = {}
    state_rows = defaultdict(list)
    counts = defaultdict(Counter)
    implied_nav = {}
    for k,r in sorted(panels.items()):
        m,d,_ = k
        h,p = q(r["held"]),F(r["mark"])
        old_raw,old_sent,old_limit = q(r["raw"]),q(r["sent"]),maybe(r["limit"])
        assert h>=0 and p>0 and h+old_raw>=0
        assert old_limit == quote(p,old_sent)
        if k in kelly:
            s = kelly[k]
            assert (q(s["held"]),F(s["price"]),q(s["archive_raw"]),q(s["archive_sent"]),maybe(s["archive_limit"])) == (h,p,old_raw,old_sent,old_limit)
            assert floor(F(s["archived_shares"])) == h+old_raw
            lots = tuple(q(s[f"{i}_{u}_lots"]) for i,u in (("sep","exact"),("sep","binary"),("once","exact"),("once","binary")))
            hold = s["classification"]=="HOLD"
            if hold:
                assert F(s["margin_min"])>0 and q(s["exact_delta"])==0 and q(s["binary_ratio_delta"])+h == lots[1] == lots[3]
            status,n = rule(h,hold,lots,F(s["shares_lower"]),F(s["shares_upper"]))
            assert status==s["rule"] and n==q(s["quantity"])
            new_raw,new_sent,new_limit = q(s["control_raw"]),q(s["control_sent"]),maybe(s["control_limit"])
            near = bool(q(s["near_r15"]))
            machine_text = (h + q(s["binary_text_delta"]),)*4 if hold else None
            classification=s["classification"]
        else:
            group=m_rows[k]
            proof=[group[v] for v in VARIANTS]
            lots=tuple(q(s["exact_target_lots"]) for s in proof)
            hold=all(s["classification"]=="hold_interior" and F(s["hold_slack"])>0 for s in proof)
            status,n=rule(h,hold,lots)
            for v,s,lot in zip(VARIANTS,proof,lots,strict=True):
                assert (q(s["held"]),F(s["effective_lot_mark_usd"]),q(s["archive_raw_signed"]),q(s["archive_submission"]),maybe(s["archive_limit"]))==(h,p,old_raw,old_sent,old_limit)
                w=F(s["exact_target_fraction"])
                assert q(s["archive_target_lots"])==h+old_raw and q(s["exact_raw_signed"])==lot-h
                assert F(s["nearest_binary64_weight"])==F(str(float(w)))
                assert w>=0
                if d in nav:
                    assert floor(w*nav[d]/p)==lot and floor(F(s["archive_weight"])*nav[d]/p)==h+old_raw
                    with localcontext() as c:
                        c.prec=40
                        val=nav[d]
                        actual=int((D(val.numerator)/D(val.denominator))*D(s["nearest_binary64_weight"])/(D(p.numerator)/D(p.denominator)))
                        assert actual==q(s["nearest_target_lots"])
                if w>0:
                    implied_nav[d]=intersect(implied_nav.get(d,(F(0),None)),(lot*p/w,(lot+1)*p/w))
                else:
                    assert lot==0
                if hold:
                    u=h*p/nav[d]
                    assert w==(u if v[1]=="exact" else F(float(u)))
            z=controls[k]
            assert (q(z["held"]),F(z["mark"]))==(h,p)
            new_raw,new_sent,new_limit=q(z["raw"]),q(z["sent"]),maybe(z["limit"])
            assert new_sent == q(proof[0]["exact_submission"]) == q(proof[2]["exact_submission"])
            near = d in nav and h>0 and abs(F(proof[0]["archive_weight"])*nav[d]/p-h) < F(4,10**13)
            machine_text=tuple(q(s["nearest_target_lots"]) for s in proof)
            classification=proof[0]["classification"]
        assert n is not None and n-h==new_raw
        assert new_limit==quote(p,new_sent)
        for raw,sent in ((old_raw,old_sent),(new_raw,new_sent)):
            assert sent==raw if raw<=0 else 0<=sent<=raw
        state_rows[m,d].append((p,old_raw,old_sent,new_raw,new_sent))
        counter=counts[m]
        counter[status]+=1
        counter["representation_sensitive"] += len(set(lots))>1
        counter["interpolation_sensitive"] += (lots[0]!=lots[2] or lots[1]!=lots[3])
        counter["mechanical_text_diff_case"] += machine_text is not None and any(x!=y for x,y in zip(lots,machine_text,strict=True))
        counter["raw_changes"] += new_raw != old_raw
        counter["submission_changes"] += new_sent != old_sent
        counter["archived_nonzero_submissions"] += old_sent!=0
        counter["new_nonzero_submissions"] += new_sent!=0
        counter["near_hold"] += near and hold
        counter["near_without_hold"] += near and not hold
        counter["zero_holding"] += h==0
        counter["exit"] += classification.upper()=="EXIT"
        report[k]={"held":h,"mark":str(p),"lots":lots,"status":status,"target":n,"before_raw":old_raw,
                   "after_raw":new_raw,"before_sent":old_sent,"after_sent":new_sent,
                   "before_limit":str(old_limit) if old_limit is not None else "",
                   "after_limit":str(new_limit) if new_limit is not None else ""}
    for day,val in nav.items():
        a,b=implied_nav[day]
        assert a<=val and (b is None or val<b)
    state_summary={}
    for k,rows in sorted(state_rows.items()):
        before=cash_interval([(a,b,quote(p,a)) for p,a,b,_,_ in rows if a>0])
        after=cash_interval([(a,b,quote(p,a)) for p,_,_,a,b in rows if a>0])
        support=intersect(before,after)
        state_summary["/".join(k)]={"cash_support":[str(v) if v is not None else None for v in support],
            "cash_archive":[str(v) if v is not None else None for v in before],
            "archive_cash_implies_control":before[0]>=after[0] and
                (after[1] is None or before[1] is not None and before[1]<=after[1]),
            "raw_changes":sum(a!=c for p,a,b,c,d in rows),"submission_changes":sum(b!=d for p,a,b,c,d in rows)}
    named={}
    for day,ticker in (("2019-12-31","FE"),("2020-04-30","CHRW")):
        k,=[k for k,r in kelly.items() if k[:2]==("H",day) and r["ticker"]==ticker]
        named["/".join(k)] = report[k]
    by_boundary={x["security_id"]:x for x in boundary["integer_boundaries"]}
    assert set(by_boundary)=={"CUSIP.713448108","CUSIP.760759100","CUSIP.92343V104"}
    for asset,c in by_boundary.items():
        k=("M",jan,asset)
        p=F(report[k]["mark"])
        h=report[k]["held"]
        assert q(c["prior_units"])==h
        archive=m_rows[k][("separate","exact")]["archive_weight"]
        assert F(archive)*nav[jan]-h*p == F(c["archived"]["distance_USD"])
        assert report[k]["before_sent"]==c["archived"]["order_shares"]
        assert floor(F(c["observed"]["distance_USD"])/p)==c["observed"]["order_shares"]
        named["/".join(k)] = report[k] | {"m2_observed_sent":c["observed"]["order_shares"]}
    return report, {
        "keys":len(report),"states":len(state_rows),"counts":{k:dict(v) for k,v in sorted(counts.items())},
        "named":named, "M_NAV_certified_hold_anchors":sorted(nav),
        "M_missing_NAV_cell_intersection_usd":{d:[str(lo),str(hi) if hi is not None else None]
                                              for d,(lo,hi) in implied_nav.items() if d not in nav},
        "common_cash_support_states":len(state_summary),
        "archive_cash_implies_control_states":sum(r["archive_cash_implies_control"] for r in state_summary.values()),
        "states_requiring_more_cash_evidence":[k for k,r in state_summary.items() if not r["archive_cash_implies_control"]],
        "state_checks":state_summary,
        "checks":["seven_sha256","input_bytes_rejected","fraction_endpoints","hold_without_epsilon","same_cash_interval","three_M2_lots"],
        "optimizer_calls":0,"trading_engine_calls":0,
    }


if __name__=="__main__":
    assert __debug__
    _, summary=compute(Path(sys.argv[1]).resolve())
    print(json.dumps(summary,indent=2,sort_keys=True))
