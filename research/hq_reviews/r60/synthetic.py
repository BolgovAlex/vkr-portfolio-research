"""Искусственный календарь и вымышленные выпуски. Ни одной цены с рынка"""
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge as b
from bridge import c, u, kit

IDS = [f"SYN.{i:03d}" for i in range(16)]
ID = IDS[0]
QUANTITIES = dict(H=1, B=2, M=3)
FIRST = "2019-12-31"
DATES = [(date(2020,1,2)+timedelta(days=i)).isoformat() for i in range(48)]


def schedule(path):
    rows = []
    for j in range(12):
        for model in c.MODELS:
            first = j*4
            rows.append(dict(slot=len(rows)+1+(36 if path == "zero" else 0), path=path,
                             model=model, signal=DATES[first-1] if first else FIRST,
                             days=DATES[first:first+4], authorization="SYNTHETIC_ONLY"))
    return rows


def decision(req):
    model, day = req["model"], req["date"]
    stock = req["account"]["stock"]
    q = QUANTITIES[model]
    expected = {ID:q} if day == DATES[3] else {}
    c.require(expected == stock, model, day, "OWN_ACCOUNT")
    n = q if day == FIRST else -q if expected else 0
    orders = []
    if n:
        orders.append(dict(security_id=ID, held=stock.get(ID,0), change=n, required_exit=False,
                           limit_cents=10500 if n > 0 else 9500))
    targets = {i:dict(shares=q if i == ID and day == FIRST else 0, rule="CELL") for i in IDS}
    return dict(status="OK", targets=targets, orders=orders, reserve_micro=max(n,0)*10500*10003,
                marks_cents=dict.fromkeys(IDS, 10000 if day in (FIRST,DATES[3]) else 10100),
                evidence={"source":"SYNTHETIC"})


class ToyData(b.Data):
    """Те же операции, что в сборке, с единственным искусственным срезом"""
    def __init__(self, path):
        self.path = path
        self.days = DATES
        self.services = b.Services()
        self.action = b.load("sol_3").process
        self.price = b.load("sol_4").process

    def install(self, signal, day, universe, coverage, events, quotes, settlement):
        k = signal, day
        base = (DATES.index(day)//4)*4
        self.src = SimpleNamespace(universe={signal:universe})
        self.grid = {signal:(DATES[base:base+4], IDS)}
        self.closes = {k:quotes}
        self.execution = {k:deepcopy(quotes)} if day == DATES[base] else {}
        self.settle = {day:settlement}
        self.coverage = {k:coverage}
        self.events = {k:events}


def session(data, req, fault):
    day, signal = req["date"], req["signal"]
    j = DATES.index(day)
    c.require(signal == (DATES[j-j%4-1] if j >= 4 else FIRST), "SYN_SIGNAL")
    account, model = req["account"], req["model"]
    c.require(account["date"] == (DATES[j-1] if j else FIRST), "SYN_PARENT")
    orders = req["orders"]
    c.require(len(orders) == int(j in (0,4)), model, day, "SYN_ORDERS")
    universe = [dict(signal=signal, security_id=i, ordinal=str(k), active="1") for k,i in enumerate(IDS)]
    coverage, events, quotes = [], [], []
    for i in IDS:
        meta = dict(date=day,signal=signal,security_id=i)
        grant = i == ID and j == 4
        coverage.append(dict(**meta, event_rows=str(int(grant)),
                             source_observation="REPORTED" if grant else "NO_SOURCE_ROW"))
        if grant:
            events.append(dict(**meta,event_type="dividends", cash_failure="False", basis_failure="False",
                               cash_per_share_usd="0.50", scheduled_date=DATES[5], usability="CONDITIONAL",
                               source_status="cash_amount_and_payable_supported"))
        p = "100.00" if j < 4 else "101.00"
        quotes.append(dict(**meta,source_rows="1",source_status="conditional_nominal_vendor_close",
                           source_close_usd=p,share_factor_from_anchor="1.0",cash_failure="false",
                           basis_failure="false",unit="USD",unit_evidence="nominal_close_candidate_usd",
                           admissible="OK",admissible_close_usd=p,reason=""))
    settle = [] if j%4 else [dict(sale_date=day,settlement_t_plus_2=DATES[j+2],
                                  first_open_strictly_after=DATES[j+3])]
    if fault == "COVERAGE":
        coverage.pop(0)
    if fault == "PRICE":
        quotes[0].update(admissible="UNKNOWN", admissible_close_usd="", cash_failure="true", reason="CASH_FAILURE")
    data.install(signal, day, universe, coverage, events, quotes, settle)
    response = data.session(signal, day, account, orders)
    if fault:
        expected = [failure(fault)]
        c.require(response["status"] == "UNKNOWN" and response["issues"] == expected, "SYN_KEY", response)
        return response
    c.require(response["status"] == "OK", "SYN_SESSION", str(response)[:320])
    reply = response["advance"]
    # На одну акцию покупка 100,03 USD, выручка 100,9697 USD и право 0,50 USD
    q = QUANTITIES[model]
    after = reply["account"]
    cash = 100000000000 + q*(-100030000 + 500000*(j>=5) + 100969700*(j>=7))
    c.require(after["cash_micro"] == cash and after["nav_micro"] ==
              100000000000 + q*(-30000 if j < 4 else 1439700), model, day, "SYN_BALANCE")
    return response


def failure(kind):
    if kind == "PRICE":
        return dict(key=f"closes/{FIRST}/{DATES[1]}/{ID}", reason="CASH_FAILURE")
    return dict(key=f"{DATES[3]}/{DATES[5]}/{ID}", reason="MISSING_COVERAGE")


def simulate(walk, path, stop, stream):
    when = 1 if stop == "PRICE" else 5
    data = ToyData(path)
    log, calls = [], []
    def call(req):
        c.require(req["path"] == path, path, "SYN_PATH")
        c.require(not calls or calls[-1] != "STOP", "SYN_CONTINUED")
        fault = stop if req["date"] == DATES[when] and req["model"] == "B" else None
        calls.append("STOP" if fault else req["op"])
        if req["op"] == "decision":
            return decision(req)
        c.require(req["op"] == "session", "SYN_OPERATION")
        return session(data, req, fault)
    def save(row):
        log.append(deepcopy(row))
        if stream is not None:
            stream(row)
    ans = walk(path, schedule(path), call, save)
    if stream is not None:
        stream.finish(ans)
    if stop:
        issue = failure(stop)
        c.require(ans["status"] == "UNKNOWN" and calls[-1] == "STOP" and
                  ans["issues"] == [issue] and log[-1]["response"]["issues"] == [issue] and
                  ans["last_common"] == DATES[when-1] and log[-1]["kind"] == "stop", "SYN_STOP", str(ans)[:200])
    else:
        c.require(ans["status"] == "OK" and ans["last_common"] == DATES[-1] and
                  len(calls) == 180 and calls.count("decision") == 36, "SYN_END", str(ans)[:200])
    return dict(scope="SYNTHETIC", path=path, variant=stop or "FULL",
                issue_key=issue["key"] if stop else "", reason=issue["reason"] if stop else "",
                last_common=ans["last_common"], calls=len(calls), records=len(log), status=ans["status"])


def test(adapter):
    name = "adapter"
    previous = sys.modules.get(name)
    sys.modules[name] = adapter
    try:
        journal = b.load("sol_2", "journal")
    finally:
        if previous is None:
            del sys.modules[name]
        else:
            sys.modules[name] = previous
    rows = []
    with TemporaryDirectory() as work:
        for path in ("nominal", "zero"):
            stream = journal.Journal(Path(work)/path, path)
            rows.append(simulate(adapter.walk, path, False, stream))
            for kind in ("COVERAGE", "PRICE"):
                rows.append(simulate(adapter.walk, path, kind, None))
        result = journal.compare_paths(Path(work)/"nominal", Path(work)/"zero")
        c.require(result["status"] == "OK" and result["equal"] and result["files_compared"] == 12,
                  "SYN_COMPARE", str(result)[:300])
    return rows
