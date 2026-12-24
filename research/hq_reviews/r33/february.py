"""Входы R33. Срез трех прежних счетов и независимые документы дат. Нет движения счета"""
import json
from fractions import Fraction
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r31.chain import rows,emit,digest,require,index
from research.hq_reviews.r31.results.astra.contract import encode
from research.hq_reviews.r30.results.sol_2.bridge import Snapshots,SnapshotPin

X = Path("research/hq_reviews")
R = X/"r25"
JAN,FIRST,LAST = "2020-01-31","2020-02-03","2020-02-28"


def load(model,folder=HERE/"inputs"):
    """Возвращает пару и внешнюю опись Sol 2. За весь набор отвечает handoff.sha256"""
    require(model in ("H","B","M"),"model")
    entry = index(rows(folder/"balances.csv"),("model","signal"))[model,JAN]
    pair = Snapshots((folder/f"{model}.account.json").read_bytes(),(folder/f"{model}.queue.json").read_bytes())
    pin = SnapshotPin("nominal",model,JAN,entry["slot"],FIRST,entry["account_sha256"],entry["queue_sha256"])
    require(digest(pair.account)==pin.account_sha256 and digest(pair.queue)==pin.queue_sha256 and
            entry["through"]==json.loads(pair.account)["as_of"]==json.loads(pair.queue)["asof"]==FIRST,model)
    return pair,pin


def documents():
    """Подготовка до расчета. Первый день нужен только для сверки начальных цен"""
    pins = index(rows(HERE/"inputs/kit.csv"),("path",))
    def checked(path):
        require(digest((ROOT/path).read_bytes())==pins[str(path),]["sha256"],path)
        return [r for r in rows(path) if r["signal"]==JAN]
    dates = [r["date"] for r in checked(R/"inputs/sessions.csv")]
    require(dates==sorted(set(dates)) and len(dates)==19 and dates[0]==FIRST and dates[-1]==LAST,"dates")
    prices = index(checked(R/"results/terra_a/closes.csv"),("date","security_id"))
    terms = index(checked(R/"results/terra_b/final/events.csv"),("date","security_id","event_type"))
    require(len(prices)==418 and len(terms)==7 and set(d for d,_,_ in terms)<=set(dates),"tape")
    for d in dates:
        quotes = {sid:r["admissible_close_usd"] for (t,sid),r in sorted(prices.items()) if t==d and r["admissible"]=="OK"}
        require(len(quotes)==22 and all(Fraction(v)>0 for v in quotes.values()),d,"marks")
        events = [r for (t,_,_),r in sorted(terms.items()) if t==d]
        yield d,encode(dict(signal=JAN,date=d,events=events)),encode(dict(signal=JAN,date=d,marks=quotes))


def prepare(folder):
    accounts = {m:json.loads(load(m,folder)[0].account) for m in "HBM"}
    monthly = []
    for d,terms,prices in documents():
        marks = json.loads(prices)["marks"]
        for m,a in accounts.items():
            require(all(s in marks for s,n in a["positions"] if n),m,d)
        monthly.append(dict(signal=JAN,date=d,role="OPENING_ONLY" if d==FIRST else "FIXED_HOLDINGS",
                         source_records=len(json.loads(terms)["events"]),prices=len(marks),
                         source_sha256=digest(terms),prices_sha256=digest(prices),authorization="NOT_GRANTED"))
    emit(folder/"february.csv",monthly)
    print("MATCH 3 starting pairs, 19 price panels, 7 events, no portfolio update")


if __name__=="__main__":
    prepare(Path(sys.argv[1]))
