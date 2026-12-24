"""Подготовить контрольную опись посессионных входов R32 без пересчета портфеля"""
from collections import defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))
from research.hq_reviews.r31.chain import ROOT,rows,emit,index,digest,require
from research.hq_reviews.r31.results.astra.contract import encode

P = Path("research/hq_reviews/r25")
KEY = ("signal","date")
EVENTS = P/"results/terra_b/final/events.csv"


def prepare():
    pins = index(rows(HERE/"inputs/kit.csv"),("path",))
    def read(name):
        require(digest((ROOT/name).read_bytes())==pins[str(name),]["sha256"],name)
        return rows(name)
    calendar = index(read(P/"inputs/sessions.csv"),KEY)
    events = index(read(EVENTS),KEY+("security_id","event_type"))
    flags = index(read(Path("research/hq_reviews/r31/inputs/events.csv")),KEY+("security_id",))
    require(len(flags)==14 and all(k in {key[:3] for key in events} for k in flags),"source keys")
    issues = {key[:2] for key in flags}
    data = defaultdict(list)
    for (signal,date,sid,kind),record in sorted(events.items()):
        require((signal,date) in calendar,"calendar",signal,date)
        data[signal,date].append(record)
    for signal,date in sorted(calendar):
        if date>"2020-02-03" and (signal,date) not in issues:
            continue
        records = data[signal,date]
        packet = encode(dict(signal=signal,date=date,events=records))
        yield dict(signal=signal,date=date,records=len(records),source_sha256=digest(packet),
                   example="EVENT_ONLY" if (signal,date) in issues else "SHORT"),packet


if __name__=="__main__":
    emit(Path(sys.argv[1])/"source_days.csv",[r for r,_ in prepare()])
