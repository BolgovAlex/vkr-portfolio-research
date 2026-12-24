"""Эталоны префиксов TEST_ONLY для независимой разработки двух сторон R32"""
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))
from research.hq_reviews.r31.results.astra.contract import encode
from research.hq_reviews.r31.chain import ROOT,rows,emit,index,digest,require

SOURCE = Path("research/hq_reviews/r31/results/astra/output/test_only.json")


def reference(root,number):
    """Только подготовка контрольного входа, в рабочем вызове нужен текущий журнал"""
    require(type(number) is int and 1<=number<=6,"prefix number")
    raw = (Path(root)/SOURCE).read_bytes()
    pins = index(rows(HERE/"inputs/kit.csv"),("path",))
    require(digest(raw)==pins[str(SOURCE),]["sha256"],"R31 document")
    state = json.loads(raw)
    require(encode(state)==raw and state["scope"]=="TEST_ONLY" and state["authorization"]=="NOT_GRANTED","source")
    del state["journal"]["events"][2*number:]
    del state["manifest"]["commitments"][number:]
    del state["results"][number:]
    last = state["results"][-1]
    require(last["slot"]==str(number) and last["step_status"]=="PASS" and
            digest(encode(state["journal"]["events"][-1]))==last["end_sha256"],number)
    return encode(state)


def previous_pin(state,links):
    events = state["journal"]["events"]
    slot = events[-2]["slot"]
    if not slot["previous_slot"]:
        return ""
    link = links[slot["path"],slot["model"],slot["signal"]]
    position = int(link["previous_slot"])
    earlier = events[2*position-2]["slot"]
    require(earlier["slot"]==link["previous_slot"]==slot["previous_slot"] and
            earlier["model"]==slot["model"] and earlier["path"]==slot["path"] and
            link["inventory_sha256"]==state["results"][-1]["inventory"]["ledger_sha256"],"prior")
    return digest(encode(dict(slot=earlier,snapshot_sha256=link["snapshot_sha256"],
                              inventory_sha256=link["inventory_sha256"])))


if __name__=="__main__":
    source = Path("research/hq_reviews/r30/results/sol_2/output/handoffs.csv")
    pins = index(rows(HERE/"inputs/kit.csv"),("path",))
    require(digest((ROOT/source).read_bytes())==pins[str(source),]["sha256"],"previous handoffs")
    links = index(rows(source),("path","model","signal"))
    data = []
    before = ""
    for i in range(1,7):
        raw = reference(ROOT,i)
        state = json.loads(raw)
        digest_now = digest(raw)
        record = state["results"][-1]
        data.append(dict(slot=i,before_sha256=before,after_sha256=digest_now,
                         end_sha256=record["end_sha256"],previous_document_sha256=previous_pin(state,links),
                         scope="TEST_ONLY",authorization="NOT_GRANTED"))
        before = digest_now
    emit(Path(sys.argv[1])/"prefixes.csv",data)
