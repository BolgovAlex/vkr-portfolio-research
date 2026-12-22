"""Подмены на отдельных копиях. Ни один тест не запускает решение"""
import csv
from dataclasses import replace
import io
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import intake as api


def tests(catalog):
    def expect(name, action, why, status="STOP"):
        try:
            action()
        except api.Refusal as exc:
            ok = exc.status == status and why in str(exc)
            return [name,status,exc.status,str(exc),"PASS" if ok else "FAIL"]
        return [name,status,"ACCEPTED","unexpected acceptance","FAIL"]

    cases = []
    t = api.SHORT[1]
    packet = catalog.forecast("H",t)
    own = catalog.nominal(packet)
    def sub(packet, key, raw):
        return replace(packet,files={**packet.files,key:raw})

    f = json.loads(packet.files["forecast.json"])
    f["ids"][0], f["ids"][1] = f["ids"][1], f["ids"][0]
    cases.append(expect("swapped_ids", lambda:catalog.consume(sub(packet,"forecast.json",api.encode(f))),
                        "forecast.json SHA-256"))
    cases.append(expect("wrong_signal", lambda:catalog.consume(replace(packet,signal=api.SHORT[0])),
                        "dated manifest"))
    wrong = json.loads(packet.lock)
    wrong["execution"] = "2020-02-04"
    cases.append(expect("wrong_next_session", lambda:catalog.consume(replace(packet,lock=api.encode(wrong))),
                        "dated manifest"))
    cases.append(expect("no_inventory",lambda:catalog.bind(packet,{},{}),"incomplete inventory","UNKNOWN"))
    cases.append(expect("foreign_inventory",lambda:catalog.bind(packet,{},
                        dict(model="B",signal=t,complete=True)),"foreign inventory"))
    cases.append(expect("future_file",lambda:catalog.consume(sub(packet,"fills.csv",b"")),
                        "unexpected input file"))
    rows = list(csv.DictReader(io.StringIO(own.files["holdings.csv"].decode())))
    fe = api.unique((r for r in rows if r["security_id"] == "CUSIP.337932107"),"FE")
    api.require(fe["held_shares"] == "148","own FE")
    fe["held_shares"] = "149"
    archive = api.table(rows,api.HELD)
    ref = api.unique((r for r in catalog.csv(api.ASTRA/"balances.csv")
                      if (r["model"],r["signal"]) == ("H",t)),"archive H")
    api.require(api.digest(archive) == ref["archive_holdings_sha256"],"archive FE")
    cases.append(expect("archive_149_for_148",lambda:catalog.consume(sub(own,"holdings.csv",archive)),
                        "holdings.csv SHA-256"))
    files = {k:v for k,v in own.files.items() if k != "forecast.json"}
    pins = json.loads(own.lock)["hashes"]
    pins["holdings.csv"] = api.digest(archive)
    cases.append(expect("replaced_pin",lambda:catalog.bind(packet,{**files,"holdings.csv":archive},
                        dict(model="H",signal=t,complete=True,hashes=pins)),"nominal state replaced"))
    fe["held_shares"] = "148"
    api.require(api.table(rows,api.HELD) == own.files["holdings.csv"],"restore own copy")
    drop = next(r for r in rows if r["security_id"] not in f["ids"] and int(r["held_shares"]) > 0)
    rows.remove(drop)
    cases.append(expect("missing_exit",lambda:catalog.consume(sub(own,"holdings.csv",
                        api.table(rows,api.HELD))),
                        "holdings.csv SHA-256"))
    m = catalog.forecast("M",t)
    b = catalog.forecast("B",t)
    cases.append(expect("boosted_for_M",lambda:catalog.consume(sub(m,"forecast.json",b.files["forecast.json"])),
                        "forecast.json SHA-256"))
    cases.append(expect("M_matrix_swap",lambda:catalog.consume(replace(m,matrices={
                        "separate":m.matrices["once"],"once":m.matrices["separate"]})),"separate file SHA-256"))
    cases.append(expect("new_proof",lambda:catalog.consume(catalog.forecast("B","2020-11-30"),verify=True),
                        "no archived proof","UNKNOWN"))
    return cases


if __name__ == "__main__":
    result = tests(api.Catalog(sys.argv[1]))
    for row in result:
        print(*row)
    sys.exit(0 if all(row[-1]=="PASS" for row in result) else 2)
