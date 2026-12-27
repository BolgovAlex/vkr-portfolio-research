"""Три заранее указанные строки D20, без допуска к годовому расчету"""
import csv
from datetime import date
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
BASE = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
REGISTRY = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
BLOB = "70017d81822e59a62beaf735258c56909e36fc68"
LOCK = "b39651d5ed3c9e3ce39250eed7df00c62cdc9784042cad6d9d1c14a2e24a78a3"
STEPS = (22, 37, 49)


def check(ok):
    if not ok:
        raise ValueError("STOP")


def digest(buf):
    return sha256(buf).hexdigest()


def lock():
    raw = (HERE.parent/"r60/references/D20.json").read_bytes()
    check(digest(raw) == LOCK)
    spec = json.loads(raw)
    check(tuple(q["row_number"] for q in spec["locators"]) == STEPS)
    return spec


LABELS = {
    "class":{"COMMON","COMMON_STOCK","COMMON_SHARES","ORDINARY","COMMON_SHARE","COMMON_STOCK_US"},
    "identity_status":{"MATCH","MATCHED","VERIFIED","PARTIAL","CONFIRMED","CUSIP_MATCH",
                       "EXACT","CUSIP_AND_CLASS","SAME_SECURITY","CUSIP_CLASS_MATCH"},
    "currency":{"USD"},
    "scheduled_pay_qualifier":{"EXACT","ON","ON_OR_BEFORE","BY","NO_LATER_THAN","SCHEDULED","DATE","EXACT_DATE"},
    "terms_status":{"CONFIRMED","ISSUER","ISSUER_CONFIRMED","PRIMARY","SECONDARY","SCHEDULED",
                    "PRIMARY_CONFIRMED","ISSUER_ANNOUNCEMENT","ANNOUNCED","ISSUER_RELEASE","VERIFIED"},
    "ex_scope":{"OTHER_VENUE","OTHER_EXCHANGE","US_PRIMARY","US_PRIMARY_EXCHANGE","PRIMARY",
                "PRIMARY_EXCHANGE","SAME_ISIN","OTHER_VENUE_SAME_ISIN","SECONDARY","ISSUER"},
}


def label(field, value):
    if not value:
        return None
    token = value.upper().replace(" ","_")
    return token if token in LABELS[field] or token == "UNKNOWN" else "UNPARSED"


def amount(value):
    if not value:
        return None
    return value if re.fullmatch(r"[0-9]{1,4}(?:[.][0-9]{1,12})?", value) else "UNPARSED"


def publication(value):
    if not value:
        return None
    if not re.fullmatch(r"2020-[0-9]{2}-[0-9]{2}", value):
        return "UNPARSED"
    return date.fromisoformat(value).isoformat()


def project(row, q):
    check(digest(json.dumps(row,sort_keys=True).encode()) == q["row_sha256"])
    check(row["ex_date"] == q["ex"] and q["ex"].startswith("2020-"))
    check(row["security_id"] == q["expected_id"] and row["symbol"] == q["symbol"])
    check(row["scheduled_pay_date"] == q["candidates"]["scheduled_pay_date"])
    record = dict(row_number=q["row_number"], row_sha256=q["row_sha256"],
                  security_id=q["expected_id"], symbol=q["symbol"], ex=q["ex"],
                  scheduled_pay_date=q["candidates"]["scheduled_pay_date"],
                  document_publication_date=publication(row["document_publication_date"]),
                  status="CANDIDATE_ONLY", admission="NOT_GRANTED")
    for field in ("class","identity_status","currency","scheduled_pay_qualifier","terms_status","ex_scope"):
        record[field] = label(field,row[field])
    for field in ("gross_per_historical_share","provider_raw_usd","provider_legacy_nominal_usd"):
        record[field] = amount(row[field])
    for field in ("terms_source","terms_locator","ex_source"):
        record[field+"_sha256"] = digest(row[field].encode()) if row[field] else None
    return record


def select(buf, spec):
    check(digest(buf) == spec["source_sha256"])
    rows = csv.reader(io.StringIO(buf.decode("utf-8-sig"),newline=""),strict=True)
    header = next(rows)
    check(header == spec["columns"] and len(header) == len(set(header)))
    pos = 1
    result = []
    for q in spec["locators"]:
        check(q["row_number"] > pos)
        while pos < q["row_number"]:
            cells = next(rows)
            if cells:
                pos += 1
        result.append(project(dict(zip(header,cells,strict=True)),q))
    return result


def read_once(dest):
    decision = json.loads((HERE/"TERMS_DECISION.json").read_bytes())
    check(decision["registry"] == REGISTRY and decision["base"] == BASE and decision["blob"] == BLOB and decision["pointers"] == LOCK)
    check(decision["independent"] == "PASS" and decision["mode"] == "THREE_TERMS_ONLY")
    check(decision["script"] == digest(Path(__file__).read_bytes()))
    check(decision["protocol"] == digest((HERE/"TERMS_PROTOCOL.md").read_bytes()))
    spec = lock()
    dest.mkdir()
    def git(*args):
        return sp.check_output(["git","--no-lazy-fetch",*args],cwd=HERE,
                               env=dict(os.environ,GIT_NO_LAZY_FETCH="1",GIT_NO_REPLACE_OBJECTS="1"),
                               stderr=sp.DEVNULL)
    gd = Path(git("rev-parse","--path-format=absolute","--git-common-dir").decode().strip())
    check((gd/"r60-hq-source-once").is_file())
    (gd/"r60-hq-terms-once").touch(exist_ok=False)
    data = select(git("cat-file","blob",BLOB),spec)
    check(len(data) == 3)
    (dest/"terms.json").write_text(json.dumps(data,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print("CANDIDATE_ONLY",len(data))


def test():
    row = dict(ex_date="2020-04-14",symbol="SYN",security_id="FIX.1",scheduled_pay_date="2020-04-29",
               document_publication_date="2020-04-01",currency="USD",identity_status="test",
               terms_status="test",scheduled_pay_qualifier="",ex_scope="test",gross_per_historical_share="0.35",
               provider_raw_usd="",provider_legacy_nominal_usd="0",terms_source="test",terms_locator="test",
               ex_source="test",comment="PRIVATE")
    row["class"] = "COMMON"
    s = io.StringIO()
    writer = csv.writer(s)
    writer.writerow(row.keys())
    writer.writerow(["OTHER"])
    writer.writerow(row.values())
    buf = s.getvalue().encode()
    q = dict(row_number=3,expected_id="FIX.1",symbol="SYN",ex="2020-04-14",
             candidates=dict(scheduled_pay_date="2020-04-29"),
             row_sha256=digest(json.dumps(row,sort_keys=True).encode()))
    spec = dict(locators=[q],columns=list(row),source_sha256=digest(buf))
    out, = select(buf,spec)
    check(out["gross_per_historical_share"] == "0.35" and out["provider_raw_usd"] is None)
    check(out["provider_legacy_nominal_usd"] == "0" and "PRIVATE" not in repr(out))
    check(publication("2024-01-01") == label("ex_scope","signal_2024") == amount("0.3 USD") == "UNPARSED")
    check(label("class","private account A42") == label("terms_status","actual payment confirmed") == "UNPARSED")
    check(label("class","common stock") == "COMMON_STOCK" and label("currency","USD") == "USD")
    for change in (dict(source_sha256="wrong"),dict(columns=[]),dict(locators=[dict(q,row_number=2)]),
                   dict(locators=[dict(q,expected_id="X")]),dict(locators=[dict(q,row_sha256="wrong")]),
                   dict(locators=[dict(q,candidates=dict(scheduled_pay_date="2020-04-28"))])):
        try:
            select(buf,dict(spec,**change))
        except ValueError:
            continue
        raise AssertionError
    print("PASS synthetic")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--test"]:
            test()
        else:
            check(len(sys.argv)==2)
            read_once(Path(sys.argv[1]))
    except Exception:
        sys.exit("STOP terms")
