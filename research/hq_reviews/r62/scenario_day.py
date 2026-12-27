"""Дневной срез с совместным условием по выплате и цене"""
from copy import copy, deepcopy
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import paired as p
from paired import b, g, require
import authorization as auth


def admitted(data, plan, attempt):
    key = p.identity(plan)[:2]
    sid = plan["security_id"]
    if sid.startswith("SYNTHETIC."):
        require(attempt is None and all(row["security_id"].startswith("SYNTHETIC.")
            for rows in (data.events[key],data.closes[key],data.src.universe[key[0]])
            for row in rows), "MIXED_INPUT")
        return "SYNTHETIC_ONLY"
    require(isinstance(attempt,auth.Attempt) and isinstance(attempt.active,g.Commands)
            and not attempt.active.blocked and attempt.active.count>0,"NOT_GRANTED")
    require(attempt.active.grid[attempt.active.count-1]["path"]==data.path and
            attempt.active.grid[attempt.active.count-1]["signal"]==key[0] and
            attempt.active.count%3==0 and attempt.start==auth.git("rev-parse","HEAD"),"ORDER")
    grant = json.loads(auth.DECISION.read_bytes())
    require(grant.get("application")==p.SCENARIO and
            auth.digest(auth.DECISION)==json.loads(auth.START.read_bytes())["approval"] and
            plan==p.assumptions()[key],"NOT_GRANTED")
    return "MODEL_ASSUMPTION"


def one_day(data, pair, attempt, account, orders, save):
    a = pair["assumption"]
    signal,day,sid = p.identity(a)
    k = signal,day
    require(not orders and pair["path"]==data.path and pair["original"]==p.sources(data,a),
            pair["key"]+"/SESSION")
    evidence = p.verify(pair,data.grid[signal][0][-1])
    scope = admitted(data,a,attempt)
    q = account["stock"].get(sid,0)
    require(type(q) is int and q>=0,"QUANTITY")
    record = dict(path=data.path,model=account["model"],scope=scope,key=pair["key"],
                  quantity_before=q,dependent=bool(q),proposal_sha256=evidence,actual="UNKNOWN")
    save(dict(record,phase="input"))
    current = data
    if q:
        current = copy(data)
        for part,attr in (("event","events"),("close","closes")):
            batch = deepcopy(getattr(data,attr)[k])
            row, = [r for r in batch if r["security_id"]==sid]
            row.update(pair["proposals"][part]["changes"])
            setattr(current,attr,{k:batch})
    answer = b.Data.session(current,signal,day,account,orders)
    require(pair["original"]==p.sources(data,a),pair["key"]+"/SOURCE_CHANGED")
    if answer["status"]=="OK":
        after = answer["advance"]["account"]["stock"].get(sid,0)
        earned = [r for r in answer["income"]["earned"] if r["security_id"]==sid]
        price = answer["market"]["prices_cents"].get(sid)
        due = Fraction(a["historical_share_usd"])*1_000_000*q
        expected = [dict(origin=day,security_id=sid,planned=a["scheduled"],amount_micro=due)] if q else []
        require(q==after and earned==expected and price==(Fraction(a["nominal_close_usd"])*100 if q else None),
                pair["key"]+"/RESULT")
        record.update(quantity_after=after,claim_micro=int(due),used_price_cents=price)
    save(dict(record,phase="result",status=answer["status"]))
    return answer


class ScenarioData(b.Data):
    def __init__(self, path, attempt, save):
        super().__init__(path)
        self.attempt = attempt
        self.save = save
        self.plan = p.assumptions()
        self.modules = dict(event=p.role("sol_3").propose,close=p.role("sol_4").propose)

    def session(self, signal, day, account, orders):
        a = self.plan.get((signal,day))
        if a is None:
            return super().session(signal,day,account,orders)
        offer = p.propose(self.path,a,p.sources(self,a),self.modules)
        return one_day(self,offer,self.attempt,account,orders,self.save)
