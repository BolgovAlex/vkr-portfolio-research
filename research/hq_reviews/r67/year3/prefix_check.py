"""Сверка с принятым участком, без переноса состояний в вычислитель"""
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

CUT = "2020-04-30"


def rows(folder):
    with (folder / "journal.jsonl").open(encoding="utf-8") as lines:
        yield from parse(lines)


def parse(lines):
    for line in lines:
        row = json.loads(line)
        date, kind = row["date"], row["kind"]
        if kind == "session" and date <= CUT:
            reply = row["response"]
            payload = [row["request"]["orders"], reply["advance"]["account"],
                       reply["market"]["fills"],reply["market"]["prices_cents"],
                       reply["income"]["earned"],reply["income"]["paid"]]
        elif kind == "decision" and (date < CUT or (date == CUT and row["model"]=="H")):
            payload = [row["request"]["account"],row["packet"],row["response"]["marks_cents"]]
        else:
            continue
        key = "/".join((date,kind,row["model"]))
        digest = sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        yield [key,digest]


def compare(folder, last):
    import evidence
    hq = Path(__file__).resolve().parents[2]
    with TemporaryDirectory() as tmp:
        first = Path(tmp)/"first"
        second = Path(tmp)/"second"
        evidence.restore(hq/"r62/annual_record",first)
        evidence.restore(hq/"r64/year2/record",second)
        base = list(rows(first/"nominal"))
        confirmed = list(rows(second/"nominal"))
    if (len(base)!=261 or len({k for k,_ in base})!=261 or confirmed[:-1]!=base
            or confirmed[-1][0]!=CUT+"/decision/H"):
        raise ValueError("PREFIX_SOURCE")
    actual = list(rows(folder))
    check = min(last,CUT)
    # Обе старые траектории читаются после фиксации собственного журнала
    # Если оборвался сам расчет H на границе, новое решение еще не заявлено
    has_h = last>CUT or any(r[0]==CUT+"/decision/H" for r in actual)
    def included(item):
        date,kind,_ = item[0].split("/")
        return (date < check or (date == check and kind == "session")
                or (check == CUT and has_h and item[0]==CUT+"/decision/H"))
    given = [r for r in confirmed if included(r)]
    observed = [r for r in actual if included(r)]
    return summarize(given,observed,check)


def summarize(given, observed, check):
    from itertools import zip_longest
    for i,(left,right) in enumerate(zip_longest(given,observed),1):
        if left!=right:
            return dict(status="STOP",last=check,index=i,expected=left,actual=right)
    return dict(status="OK",last=check, decisions=sum("/decision/" in r[0] for r in given),
                sessions=sum("/session/" in r[0] for r in given),
                sha256=sha256(json.dumps(given,separators=(",",":")).encode()).hexdigest())


def failure(path, check):
    if check["status"]=="OK":
        return None
    def key(row):
        return row[0] if row else "END"
    return "/".join(("PREFIX",path,str(check["index"]),key(check["expected"]),key(check["actual"])))
