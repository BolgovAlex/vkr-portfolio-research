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
    # На неполном дне уже принятое решение или закрытие тоже нужно сверить
    index = {key:i for i,(key,_) in enumerate(confirmed,1)}
    required = sum(key[:10]<last or (key[:10]==last and "/session/" in key)
                   for key in index)
    with (folder/"journal.jsonl").open(encoding="utf-8") as lines:
        for line in lines:
            entry = json.loads(line)
            day, kind = entry["date"], entry["kind"]
            if day > CUT:
                required = len(confirmed)
                break
            if kind == "decision_packet":
                required = max(required,index.get(day+"/decision/"+entry["model"],0))
            elif kind == "decision_ticket":
                required = max(required,index.get(day+"/decision/"+entry["model"],len(confirmed)+1)-1)
            elif kind == "stop":
                for model in entry["partial_accounts"]:
                    required = max(required,index.get(day+"/session/"+model,0))
    given = confirmed[:max(required,len(actual))]
    return summarize(given,actual,check)


def summarize(given, observed, check):
    from itertools import zip_longest
    matched_close = "2019-12-31"
    for i,(left,right) in enumerate(zip_longest(given,observed),1):
        if left!=right:
            return dict(status="STOP",last=check,matched_close=matched_close,index=i,
                        first_mismatch=min(r[0][:10] for r in (left,right) if r),
                        expected=left,actual=right)
        if left[0].endswith("/session/M") and left[0][:10]<=check:
            matched_close=left[0][:10]
    return dict(status="OK",last=check,matched_close=matched_close,decisions=sum("/decision/" in r[0] for r in given),
                sessions=sum("/session/" in r[0] for r in given),
                sha256=sha256(json.dumps(given,separators=(",",":")).encode()).hexdigest())


def failure(path, check):
    if check["status"]=="OK":
        return None
    def key(row):
        return row[0] if row else "END"
    return "/".join(("PREFIX",path,str(check["index"]),key(check["expected"]),key(check["actual"])))
