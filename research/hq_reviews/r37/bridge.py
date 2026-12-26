"""Общий архивный вход R37. Ни одна функция не исполняет команду поиска"""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r37.decision import (
    X, JAN, PILOT, index, rows, require, digest, fixtures, AUTH, receipt,
)

FILES = {"H":("candidate.json","proof.json","status.json"),
         "B":("candidate.json","proof.json","status.json"),
         "M":("certificates.json","candidates.json")}


def archive(model):
    """Вход проверки 31.01. Без готовой таблицы и без ее контрольной суммы"""
    slot = index(rows(X/"r29/inputs/slots.csv"),("model","path","signal"))[model,"nominal",JAN]
    bound = fixtures.samples.packet(ROOT,slot,"OWN")
    job = dict(slot=slot["slot"],model=model,signal=JAN,packet_lock_sha256=digest(bound.packet.lock))
    directory = ROOT/PILOT/"decisions"/(model+"_"+JAN)
    payload = {name:(directory/name).read_bytes() for name in FILES[model]}
    proof = {name:data for name,data in payload.items() if name not in ("status.json","candidates.json")}
    record = receipt(job,proof,"ARCHIVE_TEST_ONLY")
    return slot,bound,record,payload


def generate():
    data = {}
    locked = index(rows(HERE/"inputs/kit.csv"),("path",))
    for model in "HBM":
        slot,_,record,payload = archive(model)
        hashes = {name:digest(raw) for name,raw in payload.items()}
        for name,value in hashes.items():
            source = PILOT/"decisions"/(model+"_"+JAN)/name
            require(locked[str(source),]["sha256"]==value,source)
        if model=="M":
            for name in FILES[model]:
                doc = json.loads(payload[name])
                require(doc["model"]==model and doc["signal"]==JAN and doc["status"]=="PASS" and
                        doc["search_calls"]==4 and len(doc["cases"])==4,model,name)
        else:
            doc = json.loads(payload["status.json"])
            require(doc["key"]==[model,JAN] and doc["status"]=="PASS" and not doc["errors"] and
                    doc["proofs"]==doc["searches"]==len(doc["representations"])==4,model)
        data[slot["slot"]] = dict(receipt=record,payload_sha256=hashes,authorization=AUTH,submission="STOP")
    return (json.dumps(data,sort_keys=True,indent=2)+"\n").encode()


if __name__=="__main__":
    (Path(sys.argv[1])/"archive.json").write_bytes(generate())
    print("MATCH 3 January controls, 8 source files, no target table supplied")
