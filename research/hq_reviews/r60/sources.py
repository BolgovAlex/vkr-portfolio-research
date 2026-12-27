"""Опись ссылок из двух фиксированных реестров. Поиск оптимума не предусмотрен"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import platform
import re
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
BASE = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
FILES = {
    "D20": ("research/individual_d20/dividend_register.csv","70017d81822e59a62beaf735258c56909e36fc68",50),
    "D21": ("research/individual_d21/register.csv","7a2e6997084ca88ffe8a12a003a43d5f4b5d3c7c",30),
    "ENV": ("research/hq_reviews/r25/environment.json","fdcf93155691fcf26406e140a6b228fc03f404d6",1),
}


def require(cond):
    if not cond:
        raise ValueError("STOP")


def raw(name):
    file, blob, _ = FILES[name]
    spec = BASE+":"+file
    def git(*args):
        return sp.check_output(["git",*args],cwd=HERE,stderr=sp.DEVNULL)
    require(git("rev-parse",spec).decode().strip() == blob)
    content = git("cat-file","blob",blob)
    require(sp.check_output(["git","hash-object","--stdin"],cwd=HERE,input=content).decode().strip() == blob)
    return content


def selection():
    events = (HERE.parent/"r25/results/terra_b/final/events.csv").read_bytes()
    require(sha256(events).hexdigest() == "1c4354a5dc756bc3ffd093c1dd03cf67be4d31745a3ac142cc2f4fad3ea1e592")
    queue = [r for r in csv.DictReader(io.StringIO(events.decode("utf-8"),newline=""))
             if r["event_type"] == "dividends" and r["source_status"] == "unresolved_cash_amount_or_payment"]
    require(len(queue) == len({(r["date"],r["security_id"]) for r in queue}) == 13)
    require({r["source_symbol"] for r in queue} == {"DTE","ETR","MRK","T"})
    return queue


def find(raw_bytes, size, queue, group):
    rows = csv.DictReader(io.StringIO(raw_bytes.decode("utf-8-sig"), newline=""))
    headers = rows.fieldnames
    require(headers and len(set(headers)) == len(headers))
    require(all(re.fullmatch(r"[a-zA-Z0-9_]{1,90}",h) for h in headers))
    output = []
    count = 0
    for pos,row in enumerate(rows,2):
        require(None not in row and None not in row.values())
        count += 1
        for item in queue:
            symbol, ex, sid = (item[k] for k in ("source_symbol","date","security_id"))
            dates = [k for k in ("ex","ex_date","exdate","ex_date_2020","ex_date_candidate")
                     if row.get(k) == ex]
            if not dates:
                continue
            ids = {"ticker":{symbol},"symbol":{symbol},"security_id":{sid},
                   "cusip":{sid.split(".")[-1],sid},"v1_security_id":{item["v1_security_id"]}}
            relevant = [k for k in ids if row.get(k) not in (None,"","UNKNOWN")]
            matches = [k for k in relevant if row[k] in ids[k]]
            if not matches or len(matches) != len(relevant):
                continue
            fields = {}
            for k,v in row.items():
                if k in ("pay_date","payment_date","scheduled_pay_date","scheduled_payment_date","pay_date_candidate") and re.fullmatch(r"202[01]-[0-9]{2}-[0-9]{2}",v):
                    fields[k] = v
                if k in ("amount","per_share","amount_usd","amount_per_share","cash_per_share","cash_usd","dividend_usd","cash_usd_per_share","amount_per_share_usd") and re.fullmatch(r"[0-9]{1,4}(?:[.][0-9]{1,12})?",v):
                    fields[k] = v
            exact = any(h not in ("ticker","symbol") for h in matches)
            output.append(dict(source=group,row_number=pos,ex=ex,symbol=symbol,expected_id=sid,
                               match="ID_DATE" if exact else "SYMBOL_DATE",date_fields=dates,id_fields=matches,
                               candidates=fields,row_sha256=sha256(json.dumps(row,sort_keys=True).encode()).hexdigest(),
                               source_status="LOCATOR_ONLY",admission="NOT_GRANTED"))
    require(count == size)
    return dict(columns=headers,locators=output,source_sha256=sha256(raw_bytes).hexdigest())


def env():
    import numpy,scipy,scipy.optimize
    expected = json.loads(raw("ENV"))
    current = dict(python=platform.python_version(),os=platform.mac_ver()[0],arch=platform.machine(),
                   numpy=numpy.__version__,scipy=scipy.__version__,implementation=platform.python_implementation(),
                   binaries={k:sha256(Path(file).read_bytes()).hexdigest() for k,file in
                             {"python":sys.executable,"numpy":numpy._core._multiarray_umath.__file__,
                              "scipy":scipy.optimize._slsqplib.__file__}.items()})
    return dict(matches=current == expected, observed=current, same={k:v==expected.get(k) for k,v in current.items()})


def run(dest):
    gate = json.loads((HERE/"SOURCE_ADMISSION.json").read_bytes())
    require(gate["mode"] == "LOCATORS_AND_ENV_ONLY" and gate["base"] == BASE
            and gate["script"] == sha256(Path(__file__).read_bytes()).hexdigest())
    require(gate["independent"] == "PASS" and gate["annual"] == "NOT_GRANTED")
    dest.mkdir()
    gd = sp.check_output(["git","rev-parse","--path-format=absolute","--git-common-dir"],cwd=HERE).decode().strip()
    (Path(gd)/"r60-hq-source-once").touch(exist_ok=False)
    queue = selection()
    results = {k:find(raw(k),FILES[k][2],queue,k) for k in ("D20","D21")}
    results["ENV"] = env()
    for name,obj in results.items():
        (dest/(name+".json")).write_text(json.dumps(obj,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    print("LOCATOR COUNTS",len(results["D20"]["locators"]),len(results["D21"]["locators"]),
          "ENV",results["ENV"]["matches"])


def test():
    item = dict(date="2020-06-12",security_id="SYN.A",source_symbol="FAKE",v1_security_id="CLASS.A")
    header = "ex_date,symbol,security_id,pay_date,amount,comment\n"
    body = ("2020-06-12,FAKE,SYN.A,2020-07-07,0.12,untrusted\n"
            "2020-06-12,FAKE,,2022-01-01,secret,other\n"
            "2020-06-11,FAKE,SYN.A,2020-07-07,0.13,other\n"
            "2020-06-12,ABCD,SYN.B,2020-07-07,0.14,other\n")
    x = find((header+body).encode(),4,[item],"TEST")["locators"]
    require([q["match"] for q in x] == ["ID_DATE","SYMBOL_DATE"])
    require(x[0]["candidates"] == {"amount":"0.12","pay_date":"2020-07-07"} and not x[1]["candidates"])
    require("untrusted" not in repr(x))
    for sample in ("not_ex_date,previous_symbol,actual_pay_date,total_amount\n2020-06-12,FAKE,2020-07-07,100\n",
                   "ex_date,ticker,cusip\n2020-06-12,FAKE,OTHER\n"):
        require(not find(sample.encode(),1,[item],"TEST")["locators"])
    for sample in (header+body, "ex,ex\n", "ex\n1,2\n"):
        try:
            find(sample.encode(),1,[item],"TEST")
        except ValueError:
            continue
        raise AssertionError
    print("PASS synthetic only")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--test"]:
            test()
        else:
            require(len(sys.argv)==2)
            run(Path(sys.argv[1]))
    except Exception:
        sys.exit("STOP source validation")
