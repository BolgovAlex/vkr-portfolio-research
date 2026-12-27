"""Входы разбора по 30 апреля. Решения и последующие наблюдения пишутся отдельно"""
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
HQ=HERE.parent
sys.path.insert(0,str(HQ/"r62"))
import evidence

END="2020-04-30"


def read(path):
    with path.open(newline="",encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write(path,rows):
    with path.open("x",newline="",encoding="utf-8") as file:
        out=csv.DictWriter(file,fieldnames=list(rows[0]),lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def published():
    with TemporaryDirectory() as tmp:
        target=Path(tmp)/"stored"
        evidence.restore(HQ/"r64/year2/record",target)
        state=json.loads((target/"attempt.json").read_bytes())
        assert state["last_common"]=={"nominal":END} and state["status"]=="STOP"
        with (target/"nominal/journal.jsonl").open(encoding="utf-8") as file:
            for line in file:
                record=json.loads(line)
                if record["kind"]=="decision" and record["date"]<END:
                    yield record


def build(dest):
    manifest={row["path"]:row["sha256"] for row in read(HQ/"r58/inputs/manifest.csv")}
    def data(name):
        p=HQ/"r25"/name
        assert sha256(p.read_bytes()).hexdigest()==manifest[p.relative_to(HQ.parents[1]).as_posix()]
        return read(p)
    windows={r["signal"]:r for r in data("inputs/windows.csv") if r["end"]<=END}
    assert len(windows)==4
    def key(r):
        return r["model"],r["signal"],r["security_id"]
    archived=read(HQ/"r63/fixed/orders.csv")
    orders={key(o):o for o in archived}
    assert len(archived)==len(orders)==142
    planned,realized=[],[]
    needed=set()
    for r in published():
        model,s=r["model"],r["date"]
        pack,book=r["packet"],r["request"]["account"]
        assert s==book["date"] and model==book["model"]
        submitted={o["security_id"]:o for o in pack["orders"]}
        assert len(submitted)==len(pack["orders"]) and set(submitted)<=set(pack["targets"])
        for sid,target in sorted(pack["targets"].items()):
            before=book["stock"].get(sid,0)
            q=target["shares"]
            order=submitted.get(sid,{})
            n=order.get("change",0)
            price=r["response"]["marks_cents"].get(sid)
            assert type(price)==int and price>0 and (n==q-before or 0<=n<=q-before)
            assert order.get("held",before)==before
            planned.append(dict(model=model,signal=s,security_id=sid,nav_micro=book["nav_micro"],
                      cash_micro=book["cash_micro"],mark_cents=price,held=before,rule=target["rule"],
                      goal=q,order=n,limit_cents=order.get("limit_cents",""),reserve_micro=pack["reserve_micro"]))
            if n:
                o=orders.pop((model,s,sid))
                assert int(o["order"])==n and int(o["limit_cents"])==order["limit_cents"]
            needed.add((s,sid))
    assert not orders and len({key(r) for r in planned})==len(planned)
    closes={(r["signal"],r["security_id"],r["date"]):r for r in data("results/terra_a/closes.csv")
            if r["date"]<=END and (r["signal"],r["security_id"]) in needed}
    for s,sid in sorted(needed):
        for action in ("execution","end"):
            d=windows[s][action]
            row=closes[s,sid,d]
            p="UNKNOWN"
            if row["admissible"]=="OK":
                quote=Decimal(row["admissible_close_usd"])*100
                assert int(quote)==quote and quote>0
                p=int(quote)
            realized.append(dict(signal=s,security_id=sid,point=action,date=d,close_cents=p))
    registered=[r for r in data("results/terra_b/final/events.csv")
                if r["date"]<=END and (r["signal"],r["security_id"]) in needed]
    dest.mkdir()
    write(dest/"before.csv",planned)
    write(dest/"after.csv",realized)
    write(dest/"events.csv",[{k:r[k] for k in ("signal","date","security_id","event_type",
        "source_status","cash_per_share_usd","scheduled_date","usability")} for r in registered])
    print("MATCH",len(planned),"targets",len(needed),"pairs",len(realized),"prices",
          sum(r["close_cents"]=="UNKNOWN" for r in realized),"unknown",len(registered),"events")


if __name__=="__main__":
    build(Path(sys.argv[1]))
