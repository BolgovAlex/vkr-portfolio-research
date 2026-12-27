"""Входы одного пути М04. Каждая фаза получает отдельный срез"""
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
sys.path.insert(0,str(HQ/"r67/year3/annual_runtime"))
import order_gate as g
from probe import require, bridge as b
sys.path.insert(0,str(HQ/"r62"))
import paired as pair

require(pair.g is g and pair.b is b and g.HQ == HQ, "INTERFACE_VERSION")


def module(name, file):
    spec = spec_from_file_location(name, file)
    tmp = module_from_spec(spec)
    sys.modules[name] = tmp
    spec.loader.exec_module(tmp)
    return tmp


def service(n, role):
    return module("m04_"+n+"_"+role, HQ / n / "results" / role / "adapter.py").process


def checked(fn, query, status="OK"):
    q = deepcopy(query)
    r = fn(q)
    require(q == query and r["status"] == status, query["op"]+"/"+str(r.get("reason","")))
    return r


def whole(value, factor):
    price = Fraction(value) * factor
    require(price.denominator == 1 and price > 0, "USD_UNIT")
    return price.numerator


def decision_prices(req):
    """Только рабочая копия после проверки ключей, статуса и цены источником R59"""
    signal, model = req["signal"],req["model"]
    stock = req["account"]["stock"]
    account,prices = req["account"],req["projected"]
    require((model,signal)==(account["model"],account["date"]),"MARKS_ACCOUNT")
    require(stock.keys()==account["marks_cents"].keys() and stock.keys()<=prices.keys(),
            "HOLDINGS_SCOPE")
    rows, ordinals, seen = [], set(), set()
    working = deepcopy(req["marks"])
    unknown = []
    for r in working:
        sid = r["security_id"]
        require(r["signal"]==signal and sid not in seen and sid in prices, "MARKS_SCOPE")
        seen.add(sid)
        active = r["active"]=="1"
        require(r["active"] in ("0","1"),"MEMBERSHIP")
        if active:
            require(r["ordinal"] not in ordinals,"ORDINAL")
            ordinals.add(r["ordinal"])
        else:
            require(r["ordinal"]=="","INACTIVE")
        held = stock.get(sid,0)
        value = prices[sid]
        if value is None:
            require(r["nominal_mark_admitted"]=="0" and r["admission"]=="UNKNOWN","UNKNOWN_MARK")
            cents = None
            if active or held:
                unknown.append(sid)
        else:
            require(r["nominal_mark_admitted"]=="1" and r["admission"]=="CONDITIONAL" and
                    whole(r["mark_usd"],100)==value["nominal_cents"], "MARK_BASIS")
            cents = value["cents"]
            require(type(cents) is int and cents>0,"SCALED_MARK")
            r["mark_usd"] = f"{cents//100}.{cents%100:02d}"
        rows.append(dict(security_id=sid,active=active,held=held,mark_cents=cents,
                         prior_cents=account["marks_cents"].get(sid)))
    require(ordinals==set(map(str,range(1,17))) and seen==prices.keys(),"ACTIVE_SCOPE")
    check = dict(op="decision_marks",model=model,signal=signal,rows=rows,
                 cash_micro=account["cash_micro"],nav_micro=account["nav_micro"],
                 rights_micro=sum(r["amount_micro"] for r in account["rights"]),
                 pending_micro=sum(r["amount_micro"] for r in account["unsettled"]))
    return working,check,unknown


class Missing(Exception):
    """Только подтвержденная зависимость от пропуска в целой общей описи"""


def missing_cash(answer,period,stock,orders,actions,prices,execution):
    """Только датированная зависимость, установленная после успешного приема R59"""
    if answer.get("status")!="UNKNOWN" or len(answer.get("issues",[]))!=1:
        return None
    issue = answer["issues"][0]
    key,reason = issue["key"],issue["reason"]
    signal,day = period
    if reason=="MISSING_DIVIDEND_TERMS":
        for row in actions["events"]:
            sid = row["security_id"]
            if (row["signal"],row["date"],key)!=(signal,day,day+"/"+sid):
                continue
            terms = b.load("sol_3").assess_event(row,key)
            if terms.status=="UNKNOWN" and terms.reason==reason and stock.get(sid,0)>0:
                return dict(issue=issue,row=row,quantity=stock[sid])
    if key!="settlement/"+day or reason not in ("T_PLUS_2_RELEASE_UNKNOWN","SETTLEMENT_SOURCE_MISSING"):
        return None
    rows = prices["settlement"]
    if reason=="SETTLEMENT_SOURCE_MISSING":
        if rows:
            return None
    else:
        if len(rows)!=1 or rows[0]["sale_date"]!=day:
            return None
        if all(rows[0].get(k) not in (None,"","UNKNOWN") for k in
               ("settlement_t_plus_2","first_open_strictly_after")):
            return None
    for order in orders:
        sid = order["security_id"]
        if -stock.get(sid,0)<=order["change"]<0 and execution[sid]["cents"]>=order["limit_cents"]:
            return dict(issue=issue,rows=rows,signal=signal,date=day,order=order,
                        execution_cents=execution[sid]["cents"],quantity=stock[sid])
    return None


class Layer:
    def __init__(self):
        self.fx = {(r, m):service(r,m) for r in ("r74","r75")
                   for m in ("astra","sol_1","sol_2","sol_3","sol_4") if (r,m)!=("r75","sol_1")}
        self.proposers = {k:pair.role(m).propose for k,m in (("event","sol_3"),("close","sol_4"))}
        self.account = b.load("sol_2")
        self.price_source = b.load("sol_4")
        self.original_close = HQ/"r58/results/sol_4/adapter.py"

    def call(self, revision, owner, **query):
        return checked(self.fx[revision, owner], query)

    def convert(self, period, rows, phase, scale, projections, required, special, save):
        signal,day = period
        mode, factor = scale
        answer, absent = {}, []
        for raw in rows:
            sid = raw["security_id"]
            require(sid not in answer, "DUPLICATE_PRICE")
            name = "conditional_close" if phase == "close" and sid == special else phase
            row = projections[name,sid]
            require((name,signal,day,sid)==pair_key(row), "PROJECTION_ID")
            if phase=="signal":
                known = raw["nominal_mark_admitted"]=="1"
                cents = whole(raw["mark_usd"],100) if known else None
            else:
                known = raw["admissible"]=="OK"
                cents = self.price_source.admitted_price(raw, sid) if known else None
            if name=="conditional_close":
                require(known and row["status"]=="SCENARIO_ONLY"
                        and int(row["source_cents"])==cents, "PAIR_SCALE_INPUT")
                value = round(Fraction(factor)*cents)
                require(value>0 and value==int(row["m"+mode+"_cents"]),"PAIR_SCALE_RESULT")
            else:
                require(row["status"]==("OK" if known else "UNKNOWN"), "QUOTE_STATUS")
                output = checked(self.fx["r74","sol_4"],dict(op="project", signal=signal,
                    date=day,security_id=sid,regime=mode,scale=factor,phase=phase,
                    row=row,nominal_cents=cents),row["status"])
                value = output["cents"] if known else None
                if known:
                    require(output["nominal_cents"]==cents and value==round(Fraction(factor)*cents)
                            and value>0, "PROJECT")
            if not known and sid in required:
                absent.append([name,signal,day,sid])
            answer[sid] = dict(nominal_cents=cents,cents=value) if known else None
            save(dict(kind="quote", phase=name, source=raw, source_sha256=pair.fingerprint(raw),
                      raw_unit="USD", scale=factor, nominal_cents=cents, cents=value))
        require(required <= answer.keys(), "MISSING_PRICE_ROW")
        return answer,absent

    def before(self, data, account, scale, projections, save):
        day = account["date"]
        raw = data.marks(day)
        needed = set(account["stock"]) | {r["security_id"] for r in raw if r["active"]=="1"}
        prices,absent = self.convert((day,day),raw,"signal",scale,projections,needed,None,save)
        req = dict(op="handoff", model=account["model"], signal=day, account=account,
                   marks=raw, projected=prices)
        working,request,unknown = decision_prices(req)
        require(unknown==[k[3] for k in absent],"MARK_DEPENDENCY")
        marks = checked(self.fx["r74","sol_1"],request,"UNKNOWN" if absent else "OK")
        if absent:
            raise Missing(absent)
        require(marks["marks_cents"] == {i:prices[i]["cents"] for i in needed},"HANDOFF")
        require([r["security_id"] for r in working]==[r["security_id"] for r in raw],"SIGNAL_ORDER")
        for r,q in zip(raw,working,strict=True):
            i = r["security_id"]
            if prices[i] is None:
                require(q==r, "MARK_UNKNOWN")
            else:
                require(q==dict(r,mark_usd=q["mark_usd"]) and whole(q["mark_usd"],100)==prices[i]["cents"],
                        "MARK_VALUE")
        data.marks = lambda signal: deepcopy({day:working}[signal])
        save(dict(kind="marks", date=day, marks=marks))
        return data

    def apply_pair(self, data, plan, stocks, orders, factor, projections, save):
        signal,day,sid = pair.identity(plan)
        key = (signal,day)
        require(not orders,"PAIR_EXECUTION_DAY")
        offer = pair.propose("nominal",plan,pair.sources(data,plan),self.proposers)
        proof = pair.verify(offer,data.grid[signal][0][-1])
        q = stocks.get(sid,0)
        price = whole(plan["nominal_close_usd"],100)
        conditional = projections["conditional_close",sid]
        require(pair_key(conditional)==("conditional_close",signal,day,sid)
                and conditional["status"]=="SCENARIO_ONLY"
                and int(conditional["source_cents"])==price,"CONDITIONAL")
        cents = round(price*Fraction(factor[1]))
        require(cents == int(conditional["m"+factor[0]+"_cents"]) and cents>0,"CONDITIONAL_CENTS")
        terms = dict(signal=signal,date=day,security_id=sid,scheduled=plan["scheduled"],quantity=q,
                     per_share_micro=whole(plan["historical_share_usd"],1000000))
        result = self.call("r74","sol_3",op="paired_use",**terms,cents=cents,execution_day=False,
                           event_sha256=pair.fingerprint(offer["original"]["event"]),
                           close_sha256=pair.fingerprint(offer["original"]["close"]),
                           pinned_event_sha256=plan["event_sha256"],pinned_close_sha256=plan["close_sha256"],
                           scenario=pair.SCENARIO)
        require(result["used"] is bool(q),"PAIR_USAGE")
        save(dict(kind="offer", offer=offer, proposal_sha256=proof, terms=terms, result=result))
        if q:
            for part,table in (("event",data.events),("close",data.closes)):
                row, = [r for r in table[key] if r["security_id"]==sid]
                row.update(offer["proposals"][part]["changes"])
        return dict(**terms,pair=result,projected_cents=cents)

    def close(self, data, period, account, orders, scale, projections, plan, save):
        signal,day = period
        pre = account["stock"]
        record, special = None,None
        if plan:
            record = self.apply_pair(data,plan,pre,orders,scale,projections,save)
            if record["quantity"]:
                special = record["security_id"]
        actions,prices = data.slices(signal,day)
        ids = {x["security_id"] for x in orders}
        mapped, dep = {}, []
        for source,name,needed in (("closes","close",set(pre)|ids),("execution","execution",ids)):
            mapped[source],miss = self.convert(period,prices[source],name,scale,projections,
                                                needed,special,save)
            dep.extend(miss)
        lookup = self.call("r75","sol_4",op="quote_map",signal=signal,date=day,
                           first=day==data.grid[signal][0][0],closes=prices["closes"],
                           execution=prices["execution"],projected=mapped)["mappings"]
        if dep:
            raise Missing(dep)
        market = module("m04_isolated_close", self.original_close)
        source_price = market.close_cents
        def value(raw, key):
            bound = lookup[key]
            if bound is None:
                required = ids if key.startswith("execution/") else ids | set(pre)
                require(raw["admissible"]=="UNKNOWN" and raw["security_id"] not in required,
                        "UNEXPECTED_UNKNOWN")
                return source_price(raw,key)
            cents = source_price(raw,key)
            require(pair.fingerprint(raw)==bound["row_sha256"] and cents==bound["nominal_cents"]
                    and bound["cents"]==round(cents*Fraction(scale[1])),"CLOSE_LINK")
            return bound["cents"]
        market.close_cents = value
        data.services.parts["sol_4"] = market.process
        start = b.u.session(account["model"],day,signal,data.days,account)
        try:
            advance,income,result = data.services.step(start,orders,actions,prices)
        except b.Refusal as error:
            evidence = missing_cash(error.answer,period,pre,orders,actions,prices,mapped["execution"])
            if evidence is None:
                raise
            raise Missing(evidence) from error
        reply = dict(status="OK",advance=advance,income=income,market=result)
        request = dict(**start,orders=orders)
        end,checked_prices = self.account.checked_session(request,reply,{},set(data.days),
                                                         data.days[-1],day+"/SESSION")
        for sid,quote in checked_prices.items():
            require(quote==mapped["closes"][sid]["cents"],"OBSERVATION")
        if record:
            sid = record["security_id"]
            answer = self.call("r75","sol_3",op="pair_result",**record,
                               after_quantity=end["stock"].get(sid,0),earned=income["earned"],
                               prices_cents=checked_prices,orders=orders)
            save(dict(kind="pair_result", signal=signal, date=day, result=answer))
        return reply


def pair_key(row):
    return tuple(row[k] for k in ("phase","signal","date","security_id"))
