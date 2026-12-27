"""Предложения для трех заранее заданных ключей, без изменения исходных данных"""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from join_cases import TERMS, b, require, read, digest, keyed, R25


def pin(row):
    return sha256(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":"),
                             allow_nan=False).encode()).hexdigest()


def proposed():
    b.c.pins("actions","close")
    require(digest(HERE/"terms.json")==TERMS,"TERMS")
    events = keyed(R25/"results/terra_b/final/events.csv","date","security_id")
    closes = keyed(R25/"results/terra_a/closes.csv","date","security_id")
    previous = keyed(HERE/"inputs/events.csv","ex","security_id")
    rows = []
    for r in read(HERE/"terms.json"):
        key = (r["ex"],r["security_id"])
        ev, quote, control = events[key],closes[key],previous[key]
        require(ev["signal"]==quote["signal"] and ev["event_type"]=="dividends" and
                ev["source_status"]=="unresolved_cash_amount_or_payment" and ev["cash_failure"]=="True"
                and quote["reason"]=="CASH_FAILURE" and quote["admissible"]=="UNKNOWN" and
                quote["source_close_usd"]==control["source_close_usd"] and
                ev["source_symbol"]==r["symbol"] and r["scheduled_pay_date"]==control["scheduled_candidate"] and
                100*Decimal(r["gross_per_historical_share"])==Decimal(control["candidate_100_usd"]),"SCOPE")
        rows.append(dict(scenario="PLAN_CLOSE_3",signal=ev["signal"],date=r["ex"],security_id=r["security_id"],
                         v1_security_id=ev["v1_security_id"],symbol=r["symbol"],currency=r["currency"],
                         security_class=r["class"],historical_share_usd=r["gross_per_historical_share"],
                         scheduled=r["scheduled_pay_date"],nominal_close_usd=quote["source_close_usd"],
                         terms_row_sha256=r["row_sha256"],event_sha256=pin(ev),close_sha256=pin(quote),
                         scope="SCENARIO_ONLY",authorization="NOT_GRANTED"))
    require(len(rows)==len(previous)==3,"KEYS")
    return dict(scenario="PLAN_CLOSE_3",authorization="NOT_GRANTED",terms_sha256=TERMS,
                protocol_sha256=digest(HERE/"SCENARIO.md"),rows=rows)


if __name__=="__main__":
    text=json.dumps(proposed(),ensure_ascii=False,sort_keys=True,indent=2)+"\n"
    if sys.argv[1:]==["--check"]:
        require((HERE/"scenario.json").read_text()==text,"MISMATCH")
        print("MATCH three proposed rows only")
    elif sys.argv[1:]==["--prepare"]:
        with (HERE/"scenario.json").open("x",encoding="utf-8") as file:
            file.write(text)
    else:
        sys.exit("STOP select mode")
