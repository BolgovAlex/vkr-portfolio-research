"""Доступ к трем проверенным входам OWN. Без решения и движения счета"""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r34.ledger import (
    ROOT, X, Q, LAST, carry, digest, february, index, intake, require, rows,
)


def prepare(model, folder=HERE/"inputs"):
    """Ровно одна книга. Возвращает слот, передачу учета и PinnedPacket для проверки"""
    require(model in ("H","B","M"),"book")
    ref = index(rows(folder/"next.csv"),("model",))[model,]
    schedule = index(rows(X/"r29/inputs/slots.csv"),("slot",))
    slot, prior = schedule[ref["slot"],],schedule[ref["previous"],]
    require(slot["model"]==model and slot["signal"]==ref["signal"]==LAST and
            slot["previous_slot"]==prior["slot"] and slot["path"]=="nominal" and
            ref["authorization"]==slot["authorization"]=="NOT_GRANTED",model)
    def read(name):
        data = (folder/f"{model}.{name}.json").read_bytes()
        require(digest(data)==ref[name+"_sha256"],model,name)
        return data
    raw = read("account")
    read("queue")
    state = carry.ledger.restore(json.loads(raw),None,expected_sha256=ref["snapshot_sha256"])
    bridge = carry.context(ROOT).bridge
    window = bridge.grid.window(prior["signal"],model,bridge.mode)
    document, = [data for date,_,data in february.documents() if date==LAST]
    closes = {key:Q(price) for key,price in json.loads(document)["marks"].items()}
    value = carry.ledger.measure(state,closes)
    require(value.nav==Q(ref["nav_usd"]) and ref["binding"]=="PASS" and ref["searches"]=="0",model,"NAV")
    handoff = bridge.successor(prior,window,state,value,closes,ref["snapshot_sha256"])
    require(handoff.inventory==read("inventory"),model,"inventory")
    bound = intake.prepare(ROOT,slot,handoff,account_bytes=raw,account_sha256=ref["account_sha256"],
                           inventory_sha256=ref["inventory_sha256"])
    require(digest(bound.packet.lock)==ref["packet_lock_sha256"] and
            digest(bound.packet.files["forecast.json"])==ref["forecast_sha256"],model,"lock")
    return slot,handoff,bound


if __name__=="__main__":
    for m in "HBM":
        prepare(m,Path(sys.argv[1]) if len(sys.argv)>1 else HERE/"inputs")
    print("MATCH 3 restored nominal packets, 0 searches")
