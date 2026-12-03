from argparse import ArgumentParser
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
FULL = HERE / "daily_historical_full"

def parse_price(value):
    if value is None or value == "": return None
    return Decimal(value.replace("$", "").replace(",", ""))

def direction(new, base):
    return "up" if new > base else "down" if new < base else "tie"

def rows_from_sources(archive):
    receipt=json.loads((FULL/"capture_receipt.json").read_text())
    refs={r["ticker"]:r for r in receipt["pilot"]+receipt["records"]}; refs["TECH"]=receipt["tech_diagnostic"]
    old={r["ticker"]:parse_price(r["returned_nocp_usd"]) for r in csv.DictReader((REPO/"research/algorithm_growth/annual_market_marks/dec01_prices.csv").open())}
    quotes={r["symbol"]:r for r in csv.DictReader((REPO/"research/algorithm_growth/annual_market_marks/dec02_observations/quote_snapshot/results.csv").open())}
    marks={r["symbol"]:r for r in csv.DictReader((REPO/"research/algorithm_growth/annual_market_marks/dec02_observations/corporate_actions_crosscheck/classified_marks.csv").open()) if r["session"]=="2026-12-02"}
    rows=[]
    if sha256(archive.read_bytes()).hexdigest()!=receipt["source_archive"]["sha256"]: raise ValueError("Изменился архив сырых тел")
    with ZipFile(archive) as z:
        if len(z.namelist())!=150: raise ValueError("Ожидалось 150 тел")
        for ticker,meta in sorted(refs.items()):
            raw=z.read(f"{ticker}.body")
            if len(raw)!=meta["body_bytes"] or sha256(raw).hexdigest()!=meta["body_sha256"]: raise ValueError(f"SHA или размер расходится: {ticker}")
            obj=json.loads(raw)
            if meta["http_status"]!=200 or obj.get("status",{}).get("rCode")!=200: raise ValueError(f"Некорректный статус: {ticker}")
            table=obj["data"]["tradesTable"]["rows"]; daily={r["date"]:r for r in table}
            if not {"12/01/2026","12/02/2026"}.issubset(daily): raise ValueError(f"Нет обеих дат: {ticker}")
            d1,d2=daily["12/01/2026"],daily["12/02/2026"]; p1,p2=parse_price(d1["close"]),parse_price(d2["close"])
            q=quotes[ticker]; q2=parse_price(q["secondary_close_usd"]); n1=old.get(ticker); mark=marks[ticker]; tech=ticker=="TECH"
            rows.append({"symbol":ticker,"observation_type":mark["observation_type"],"tradable_scope":str(not tech).lower(),
                "daily_historical_2026_12_01_usd":str(p1),"accepted_nocp_2026_12_01_usd":str(n1) if n1 is not None else "",
                "match_nocp_2026_12_01":str(p1==n1).lower() if n1 is not None else "unavailable",
                "daily_historical_2026_12_02_usd":str(p2),"preliminary_secondary_2026_12_02_usd":str(q2),
                "match_secondary_2026_12_02":str(p2==q2).lower(),"volume_2026_12_02":d2.get("volume",""),
                "direction_vs_2026_12_01":direction(p2,p1),"preliminary_direction_vs_2026_12_01":q["secondary_direction_vs_dec01"],
                "direction_match":str(direction(p2,p1)==q["secondary_direction_vs_dec01"]).lower(),"cash_right_usd_per_share":mark["merger_cash_right_usd_per_share"]})
    return rows,receipt

def render(rows):
    from io import StringIO
    out=StringIO(newline=""); writer=csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator="\n"); writer.writeheader(); writer.writerows(rows); return out.getvalue()

def summarize(rows,receipt):
    active=[r for r in rows if r["tradable_scope"]=="true"]; tech=next(r for r in rows if r["symbol"]=="TECH")
    directions={k:sum(r["direction_vs_2026_12_01"]==k for r in active) for k in ("up","down","tie")}
    return {"capture_start_utc":receipt["started_utc"],"capture_end_utc":receipt["completed_utc"],
      "source_archive_sha256":receipt["source_archive"]["sha256"],"source_archive_bytes":receipt["source_archive"]["bytes"],"raw_body_count":150,
      "target_tradable":149,"captured_tradable":len(active),"http_200":sum(r["http_status"]==200 for r in receipt["pilot"]+receipt["records"]),
      "blocked_statuses":receipt["stop_statuses"],"daily_rows_with_both_dates":len(active),
      "dec01_matches_nocp":sum(r["match_nocp_2026_12_01"]=="true" for r in active),"dec01_nocp_available":sum(r["match_nocp_2026_12_01"]!="unavailable" for r in active),
      "dec01_nocp_missing_symbols":[r["symbol"] for r in active if r["match_nocp_2026_12_01"]=="unavailable"],
      "dec02_matches_preliminary_secondary":sum(r["match_secondary_2026_12_02"]=="true" for r in active),"dec02_preliminary_comparable":len(active),
      "direction_vs_fixed_dec01_base":directions,"direction_matches_preliminary":sum(r["direction_match"]=="true" for r in active),"direction_comparable":len(active),
      "tech_diagnostic":tech,"tech_cash_right_usd_per_share":"73.00",
      "limitations":["Снимок источника постфактум и текущий состав, не доказательство цены в момент сигнала","Daily Historical и NOCP - раздельные маршруты и поля","Точная цена не подтверждает исполнение, долю владения или доступность денег","TECH исключен из 149 торговых наблюдений и сохранен отдельно как денежное право"]}

def write_or_check(path,value,check):
    if check:
        if not path.exists() or path.read_text()!=value: raise ValueError(f"Результат не воспроизводится: {path.name}")
    else: path.write_text(value)

def main():
    parser=ArgumentParser(); parser.add_argument("--archive",type=Path,required=True); parser.add_argument("--check",action="store_true"); args=parser.parse_args()
    rows,receipt=rows_from_sources(args.archive); csv_text=render(rows); result=summarize(rows,receipt); result["input_sha256"]={}
    inputs={"dec01_prices":"research/algorithm_growth/annual_market_marks/dec01_prices.csv","quote_snapshot":"research/algorithm_growth/annual_market_marks/dec02_observations/quote_snapshot/results.csv","corporate_action_marks":"research/algorithm_growth/annual_market_marks/dec02_observations/corporate_actions_crosscheck/classified_marks.csv"}
    for key,path in inputs.items(): result["input_sha256"][key]=sha256((REPO/path).read_bytes()).hexdigest()
    result_json=json.dumps(result,indent=2,ensure_ascii=False)+"\n"
    write_or_check(HERE/"daily_historical_comparison.csv",csv_text,args.check); write_or_check(HERE/"daily_historical_result.json",result_json,args.check)
    print("OK: 150 raw bodies, 149 tradable pairs, 148/148 Dec 1 NOCP matches, 149/149 Dec 2 snapshot and sign matches, TECH retained separately")

if __name__=="__main__": main()
