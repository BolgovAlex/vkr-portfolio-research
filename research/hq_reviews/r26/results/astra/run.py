"""Одна сборка входов R26 и проверка существующих свидетельств R25"""
from collections import defaultdict
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import intake as api
from test_intake import tests

HEADERS = {
    "intake": "signal model execution method forecast_sha256 separate_sha256 once_sha256 order_sha256 weight active scenarios forecast_status state_status certificates",
    "matrices": "signal model interp file_sha256 expected_sha256 consumer_sha256 status",
    "states": "signal model positions state_sha256 holdings_sha256 marks_sha256 inventory_sha256 status",
    "certificates": "signal model interp current matrix_sha256 positions verifier status",
    "tests": "case expected observed reason test_status",
    "issues": "signal model action status reason",
}
ERRORS = (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError, csv.Error)


def issue(data, t, m, action, exc):
    status = getattr(exc,"status","UNKNOWN" if isinstance(exc,(FileNotFoundError,KeyError)) else "STOP")
    data["issues"].append([t,m,action,status,str(exc)])
    return status


def examine(catalog, t, m, data):
    row = [t,m,catalog.calendar[t],api.METHOD[m],"","","","","1/60",16,60,
           "UNKNOWN","NOT_RUN",0]
    data["intake"].append(row)
    action = "forecast"
    try:
        packet = catalog.forecast(m,t)
        lock = json.loads(packet.lock)
        seq = api.digest(api.encode(lock["ids"]))
        result = catalog.consume(packet)
        actual = result["matrices"]
        row[4:8] = [lock["hashes"]["forecast.json"],actual["separate"],actual["once"],seq]
        for mode in api.MODES:
            expected = lock["matrices"][mode]
            api.require(actual[mode] == expected["matrix_sha256"],mode+" consumer")
            data["matrices"].append([t,m,mode,expected["file_sha256"],expected["matrix_sha256"],actual[mode],"PASS"])
        row[11] = "PASS"
        if t not in api.SHORT:
            return
        action = "nominal state"
        own = catalog.nominal(packet)
        ready = catalog.consume(own)
        api.require(ready["matrices"] == actual and ready["positions"] >= 16, "state binding")
        n = ready["positions"]
        pins = json.loads(own.lock)["hashes"]
        data["states"].append([t,m,n,pins["state.csv"],pins["holdings.csv"],pins["marks.csv"],
                               api.digest(own.lock),"PASS"])
        row[12] = "PASS"
        # Файлы доказательств и контроля доступны только после приема входа
        action = "R22 verify"
        answer = catalog.consume(own,verify=True)
        api.require(answer["matrices"] == actual and answer["positions"] == n and answer["certificates"] == 4,
                    "certificate coverage")
        role = "sol_1" if m == "M" else "astra"
        for mode in api.MODES:
            for current in ("exact","binary64"):
                data["certificates"].append([t,m,mode,current,actual[mode],n,role+"/verify.py","PASS"])
        row[13] = 4
    except ERRORS as exc:
        status = issue(data,t,m,action,exc)
        if action == "forecast":
            row[11] = status
        elif action == "nominal state":
            row[12] = status


def build(root, data):
    c = api.Catalog(root)
    for t in c.calendar:
        for m in api.METHOD:
            examine(c,t,m,data)
        h, _, markowitz = data["intake"][-3:]
        if h[11] == markowitz[11] == "PASS" and h[4:8] != markowitz[4:8]:
            data["issues"].append([t,"H/M","history","STOP","forecast, order or matrix mismatch"])
    try:
        data["tests"] = tests(c)
        for name, _, _, reason, status in data["tests"]:
            if status != "PASS":
                data["issues"].append(["","",name,"STOP",reason])
    except ERRORS as exc:
        issue(data,"","","mutations",exc)
    if not data["issues"]:
        for name,n in (("intake",36),("matrices",72),("states",6),("certificates",24),("tests",12)):
            api.require(len(data[name]) == n,name+" coverage")
        api.require(len({r[3] for r in data["matrices"]}) == 48,"matrix files")
        api.require(sum(r[2] for r in data["states"]) == 106, "short input positions")


def run(root, out):
    out.mkdir()
    data = defaultdict(list)
    try:
        build(root,data)
    except ERRORS as exc:
        issue(data,"","","source or coverage",exc)
    for name, title in HEADERS.items():
        fields = title.split()
        records = [dict(zip(fields,row,strict=True)) for row in data[name]]
        (out/(name+".csv")).write_bytes(api.table(records,fields))
    status = "STOP" if any(r[3] == "STOP" for r in data["issues"]) else "UNKNOWN" if data["issues"] else "PASS"
    info = dict(status=status, base=json.loads((api.HERE/"inputs.json").read_bytes())["base"],
                rows={k:len(data[k]) for k in HEADERS}, searches=0, trades=0,
                sha256={p.name:api.digest(p.read_bytes()) for p in sorted(out.glob("*.csv"))})
    (out/"result.json").write_text(json.dumps(info,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    print(status,info["rows"])
    return {"PASS":0,"UNKNOWN":3,"STOP":2}[status]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(*map(Path,sys.argv[1:])))
