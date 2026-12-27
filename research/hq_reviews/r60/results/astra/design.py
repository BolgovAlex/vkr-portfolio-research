"""Два искусственных счета. Формулы заданы до оценки, без выбора параметров"""
import hashlib
import struct
from bisect import bisect_right
from copy import deepcopy
from fractions import Fraction as Q

DAY = "2019-12-31"
NEXT = "2020-01-02"
METHODS = {"H": "history", "B": "boosted_market"}
MODES = (("separate", "exact"), ("separate", "binary64"), ("once", "exact"), ("once", "binary64"))
F, U, V = Q(3, 10000), Q(1, 10), Q(4, 5)
NAV = 100000


def levels(model, j):
    if model == "H":
        middle = [40000]*7 + [9700, 10000] + [-20000]*7
        width = 40
    else:
        middle = [60000]*8 + [6000]*8
        width = 400
    return [(middle[j]+d)/1_000_000 for d in (-width, 0, width)]


def price(model, j):
    if model == "H":
        return {7: "100", 8: "233.26"}.get(j, str(120+17*j))
    return "333.26" if j == 0 else str(90+17*j)


def interpolate(u, q, mode):
    a, b, d = q
    values = (max(-1., a-(b-a)/6), a, b, d, d+(d-b)/6)
    knots = (0., .05, .5, .95, 1.)
    i = bisect_right(knots, u)-1
    slope = (values[i+1]-values[i]) / (knots[i+1]-knots[i])
    offset = u-knots[i]
    if mode == "once":
        return float(Q(values[i])+Q(slope)*Q(offset))
    return values[i]+slope*offset


def matrix(doc, mode):
    quantiles, = doc["forecasts"].values()
    rows = [[interpolate(u, q, mode) for u, q in zip(rank, quantiles, strict=True)]
            for rank in doc["ranks"]]
    raw = b"".join(struct.pack("<d", value) for row in rows for value in row)
    return rows, hashlib.sha256(raw).hexdigest()


def intervals():
    def stamp(i, day):
        return f"{2010+i//12:04d}-{1+i%12:02d}-{day:02d}"
    return [[stamp(i, 10), stamp(i, 11), stamp(i+1, 11)] for i in range(60)]


def request(model: str) -> dict:
    method = METHODS[model]
    ids = [f"FICT.{model}.{i:02}" for i in range(1, 17)]
    spans = intervals()
    ranks = [[(((s-j-1 if model == "H" else j-s) % 60)+.5)/60 for j in range(16)]
             for s in range(60)]
    doc = dict(signal=DAY, ids=ids, weight="1/60", intervals=spans, ranks=ranks,
               forecasts={method: [levels(model, j) for j in range(16)]},
               training_dates=[spans[0][0], spans[-1][0]], last_train_exit=spans[-1][2])
    holdings, quotes = [], []
    for j, sid in enumerate(ids):
        n = 30 if model == "H" and j == 7 else 0
        p = price(model, j)
        holdings.append(dict(model=model, signal=DAY, security_id=sid, held_shares=str(n), mark_usd=p))
        quotes.append(dict(signal=DAY, security_id=sid, active="1", signal_at_utc=DAY+"T23:00:00+00:00",
                           next_session=NEXT, mark_usd=p))
    state = dict(model=model, signal=DAY, nav_usd=str(NAV), settled_usd="97000" if model == "H" else str(NAV),
                 unsettled_usd="0", rights_usd="0")
    return dict(op="stage", model=model, date=DAY, state=state, holdings=holdings, quotes=quotes,
                forecast=doc, matrix_sha256={m: matrix(doc, m)[1] for m in ("separate", "once")})


def date_control(original):
    """Только проверка совместимости одного и того же H с более поздней меткой"""
    req = deepcopy(original)
    if req["date"] != DAY or req["model"] != "H":
        raise ValueError("H only")
    label = "2020-01-31"
    req["date"] = req["forecast"]["signal"] = req["state"]["signal"] = label
    for row in req["holdings"] + req["quotes"]:
        row["signal"] = label
    for row in req["quotes"]:
        row.update(signal_at_utc=label+"T23:00:00+00:00", next_session="2020-02-03")
    return req
