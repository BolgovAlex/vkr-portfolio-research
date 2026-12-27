"""Связь аналитических примеров с кассой и возможных позиций с календарем"""
from copy import deepcopy
import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import probe
from probe import bridge as b, require, digest, encode

R60 = HERE.parent/"r60/results"
R25 = HERE.parent/"r25"
TERMS = "2eede027ad130768a3df01f428018de6c3f796c3ea0541c15e1075b355cb601f"


def save(out, name, rows):
    with (out/(name+".csv")).open("x",encoding="utf-8",newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def integer(text, unit):
    x = Fraction(text)*unit
    require(x.denominator == 1, "UNITS")
    return int(x)


def read(path):
    return json.loads(path.read_bytes())


def packet_input(req, targets):
    if req["model"] == "M":
        packet = read(R60/"sol_1/output/packet_request.json")
        require(encode(packet["targets"]) == encode(targets), "M_ORACLE")
        return packet
    info = req["state"]
    require(info["unsettled_usd"] == info["rights_usd"] == "0","ARTIFICIAL_CASH")
    held = {r["security_id"]:int(r["held_shares"]) for r in req["holdings"] if int(r["held_shares"])}
    prices = {r["security_id"]:integer(r["mark_usd"],100) for r in req["quotes"]}
    account = dict(date=req["date"],model=req["model"],stock=held,unsettled=[],rights=[],
                   marks_cents={key:prices[key] for key in held},
                   nav_micro=integer(info["nav_usd"],10**6),cash_micro=integer(info["settled_usd"],10**6))
    universe, marks = [], []
    for pos,row in enumerate(req["quotes"],1):
        universe.append(dict(ordinal=str(pos),active=row["active"],security_id=row["security_id"],
                             signal=row["signal"]))
        marks.append(dict(row,ordinal=str(pos),admission="CONDITIONAL",nominal_mark_admitted="1",
                          mark_status="conditional_nominal_close",source_next_session=row["next_session"]))
    return dict(model=req["model"],date=req["date"],account=account,op="packet",
                universe=universe,marks=marks,targets=targets)


def check_h(request, expected):
    root = R60/"astra"
    sys.path.insert(0,str(root))
    try:
        import checks, design
        original = read(root/"output/H.json")
        require(request == design.date_control(original), "LABEL_CHANGE")
        client = b.load("astra")
        with TemporaryDirectory() as work:
            folder = Path(work)/"original"
            response = client.process(original,folder)
            require(response["status"] == "STOP" and response["issues"][0]["reason"] == "initial balance"
                    and not folder.exists(), "INITIAL_POSITION")
        targets, proofs, lots = checks.certify_case(request,client.kernel)
        require(encode(targets) == encode(expected) and len(proofs)==4 and len(lots)==64, "H_ORACLE")
    finally:
        sys.path.pop(0)


def test_cases():
    records = []
    services = b.Services()
    for model in probe.ROLES:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)/"stage"
            plan, call, verification, expected = probe.prepare(model,work)
            req = dict(verification,op="stage")
            if model == "H":
                check_h(req,expected)
            refused = call(verification,work)
            require(refused["status"] == ("UNKNOWN" if model=="M" else "STOP") and
                    bool(refused["issues"]) and "targets" not in refused, "NO_RESULT")
        packet = packet_input(req,expected)
        prep = deepcopy(packet)
        del prep["targets"]
        prep["op"] = "prepare"
        prepared = services.call(prep)
        require(all(prepared[k] == req[k] for k in ("state","holdings","quotes")), "ACCOUNT_"+model)
        result = services.call(packet)
        cash = packet["account"]["cash_micro"]
        reserve = sum(order["change"]*order["limit_cents"]*10003 for order in result["orders"]
                      if order["change"] > 0)
        require(result["reserve_micro"] == reserve <= cash,"RESERVE")
        if model == "M":
            require(result == read(R60/"sol_1/output/packet_expected.json"),"PACKET_M")
        records.append(dict(model=model,date=req["date"],scope="SYNTHETIC_ORACLE_ONLY",
                            original_stage="STOP_INITIAL_BALANCE" if model=="H" else "OK",
                            prepared_files=len(plan["files"]),unexecuted_verify=refused["status"],
                            lots=len(expected),hold=sum(r["rule"]=="HOLD" for r in expected.values()),
                            orders=len(result["orders"]),cash_micro=cash,reserve_micro=reserve,
                            residual_micro=cash-reserve,searches=0,annual="NOT_GRANTED"))
    return records


def keyed(path, *keys):
    return b.c.index(b.c.read(path), *keys)


def join_events():
    path = HERE/"terms.json"
    require(digest(path)==TERMS,"TERMS")
    dates = [q["date"] for q in b.c.read(R25/"inputs/sessions.csv")]
    require(len(dates)==252 and dates == sorted(set(dates)) and dates[-1]=="2020-12-30","HORIZON")
    timing = keyed(R60/"sol_3/output/payment_timing.csv","origin","security_id")
    quotes = keyed(R60/"sol_4/output/active_price_evidence.csv","date","security_id")
    gaps = keyed(R60/"sol_4/output/gap_thresholds.csv","date","security_id")
    trades = keyed(R60/"sol_4/output/threshold_witnesses.csv","session","security_id","side")
    closes = keyed(R25/"results/terra_a/closes.csv","date","security_id")
    terms = b.c.index(read(path),"ex","security_id")
    require(len(terms)==3 and terms.keys()==timing.keys()==quotes.keys() and len(gaps)==43,"KEYS")
    for session,side,first in (("2020-02-03","BUY",547),("2020-03-02","SELL",1056)):
        witness = trades[(session,"CUSIP.233331107",side)]
        require(int(witness["first_refusal_whole_cents"])==first,"DTE")
    results = []
    for key,rec in sorted(terms.items()):
        ex,sid = key
        p,t,g,c = quotes[key],timing[key],gaps[key],closes[key]
        require(p["signal"]==g["signal"]==c["signal"]==t["key"].split("/")[0] and
                g["baseline_applicability"]==p["applicability"]=="NEEDED_IF_HELD","WINDOW")
        require(p["d20_row_sha256"]==t["d20_row_sha256"]==rec["row_sha256"] and
                p["d20_row"]==t["d20_row"]==str(rec["row_number"]) and
                p["symbol"]==t["symbol"]==rec["symbol"] and rec["currency"]=="USD" and
                rec["class"]=="COMMON" and rec["admission"]==t["admission"]==p["d20_admission"]=="NOT_GRANTED",
                "TERMS_SCOPE")
        require(c["unit"]=="USD" and c["admissible"]==p["nominal_close_status"]=="UNKNOWN" and
                not c["admissible_close_usd"] and c["reason"]=="CASH_FAILURE", "CLOSE")
        due = rec["scheduled_pay_date"]
        require(p["d20_scheduled_pay_date_candidate"]==t["planned_locator"]==due,"DUE")
        count = sum(ex <= day < due for day in dates)
        require(count==int(t["pending_closes_in_scope"]) and
                int(t["year_end_open_right_coefficient"])==int(due>dates[-1]),"DAYS")
        entry = g["buy_session_cents"]
        deal = trades[(entry,sid,"BUY")]
        window_entries = [v for (day,sec,side),v in trades.items() if sec==sid and side=="BUY"
                          and v["signal"]==p["signal"] and day<=ex]
        require(len(window_entries)==1,"WINDOW_ENTRY")
        local = window_entries[0]
        local_margin = int(local["limit_cents"])-int(local["price_cents"])
        margin = int(deal["limit_cents"])-int(deal["price_cents"])
        require(entry<=ex and margin>=local_margin>=0 and margin==int(g["buy_max_inclusive_cents"]) and
                int(g["buy_first_refusal_whole_cents"])==margin+1, "MARGIN")
        gross = Decimal(rec["gross_per_historical_share"])*100
        delta = gross-Decimal(rec["provider_raw_usd"])*100
        results.append(dict(ex=ex,symbol=rec["symbol"],security_id=sid,prior_transitions=dates.index(ex),
                            current_entry=local["session"],current_margin_cents=local_margin,
                            entry_with_max_margin=entry,entry_cents=deal["price_cents"],
                            buy_limit_cents=deal["limit_cents"],max_slippage_cents=margin,
                            first_refusal_cents=margin+1,source_close_usd=c["source_close_usd"],
                            close_status=c["admissible"],candidate_100_usd=gross,
                            difference_100_usd=delta,scheduled_candidate=due,
                            pending_closes=count,first_cash_signal=t["first_signal_with_model_cash"],
                            status="CANDIDATE_ONLY",annual="NOT_GRANTED"))
    return results


def write_common(out):
    import price_figure
    events = join_events()
    save(out,"events",events)
    save(out,"analytic",test_cases())
    (out/"entry.svg").write_text(price_figure.render(events),encoding="utf-8")
