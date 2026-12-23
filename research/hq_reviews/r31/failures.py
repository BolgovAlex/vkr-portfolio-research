"""Адресные пробы передачи в учет. Только отдельные искусственные состояния"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))
from research.hq_reviews.r31.chain import ROOT,bridge,session,ledger,index,rows,emit,require,Z
from research.hq_reviews.r30.results.sol_2 import cases


def one(b,j,case):
    day,mrk,qty = cases.JUNE,int(case=="held_mrk"),(7 if case=="other_quantity" else 3)
    held = {cases.VRSK:qty}
    if mrk:
        held[cases.MRK] = mrk
    state = ledger.initial("H",cases.JUNE_PRIOR,b.mode,"100000",held)
    slot = b.signals["nominal","H",cases.MAY]
    pair,pin,_ = bridge.seal_pair(slot,state,j.queue)
    called = []
    def handler(root,source,document,expected,queue,positions,phase,*,synthetic):
        called.append(True)
        evidence = j.proof + (b" " if case=="wrong_bytes" else b"")
        if case=="other_path":
            source = b.signals["zero","H",cases.MAY]
        if case=="lost_phase":
            phase = b""
        extra = dict(proof=evidence,proof_sha256=j.proof_sha) if synthetic else {}
        return session.step(root,source,document,expected,queue,positions,phase,synthetic=synthetic,**extra)
    def quote(date,sid):
        row = cases.quote_for(slot)(date,sid)
        if case=="missing_price" and sid==cases.VRSK:
            row.update(status="UNKNOWN",source_status="UNKNOWN",reason="missing_required_close")
        return row
    result = b.advance_day(slot,day,pair,pin,quote=quote,handle_day=handler,
                  origin_tape=j.origin_tape,origin_sha256=bridge.digest(j.origin_tape),
                  synthetic=case!="baseline",expected_evidence_sha256=j.proof_sha)
    reasons = sorted({r["reason"] for r in result.issues})
    require(called==[True],case,"handler")
    applied = sum(int(r["applied"]) for r in result.conditions)
    if case=="matched":
        require(result.committed and result.status=="CONDITIONAL" and applied==2 and result.through==day
                and result.snapshots.account!=pair.account and result.snapshots.queue!=pair.queue
                and result.valuation.rights==ledger.money("0.81")
                and all(r["source_status"]=="STOP" for r in result.conditions),case,result.issues)
    else:
        require(not result.committed and result.snapshots==pair and not applied and result.through==pin.date
                and result.status==("UNKNOWN" if case=="missing_price" else "STOP") and reasons,case,result.issues)
    return dict(case=case,path=slot["path"],model=slot["model"],date=day,vrsk_shares=qty,mrk_shares=mrk,
                status=result.status,through=result.through,applied=applied,committed=int(result.committed),
                new_right_usd=ledger.text(result.valuation.rights) if result.committed else "",
                account_before=pin.account_sha256,account_after=bridge.digest(result.snapshots.account),
                queue_before=pin.queue_sha256,queue_after=bridge.digest(result.snapshots.queue),
                reasons="|".join(reasons))


def run(out):
    b = bridge.Bridge(ROOT)
    j = cases.June(b)
    controls = index(rows(Z/"inputs/june.csv"),("case",))
    data = [one(b,j,k) for k, in controls]
    for r in data:
        ref = controls[r["case"],]
        require(all(str(r[k])==ref[k] for k in ("status","through","vrsk_shares","mrk_shares","applied")),r)
    data.extend(one(b,j,k) for k in ("other_path","lost_phase","missing_price"))
    emit(out/"failures.csv",data)
    print("MATCH 1 conditional day, 7 unchanged pairs after refusal")


if __name__=="__main__":
    run(Path(sys.argv[1]))
