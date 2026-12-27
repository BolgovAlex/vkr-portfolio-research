"""Аналитические свидетельства без журнала исполнения или численных шагов"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import adapter

K = adapter.kernel
C = K.common
IDS = [f"TEST.{i:02}" for i in range(16)]
EXIT = "TEST.EXIT"
DAY = "2020-03-31"
NAV = Q(2**20)
F, U, V = C.FEE, C.U, C.V


def profile(name):
    """Фиксированные доли, центры квантилей и независимое аналитическое решение"""
    zero = Q()
    if name == "mixed":
        A = Q(262135, 262144)
        m = U*A
        x = [m]*7 + [m/2]*2 + [zero]*7
        old = [m, m+Q(1,64)] + [m-Q(1,128)]*5 + [m/2-Q(1,64), m/2+Q(1,64)] + [zero]*7
        e = (1-A)/F - sum(abs(v-t) for v, t in zip(x, old))
        labels = ["cap_hold", "cap-"] + ["cap+"]*5 + ["buy", "sell"] + ["zero"]*7
        lam, beta = Q(1,64), Q(1,32)
        h = F*(1+V*lam+7*U*beta)
        r = [lam+beta, lam+beta-h] + [lam+beta+h]*5 + [lam+h, lam-h] + [zero]*7
    elif name == "sales":
        old = [Q(7,64)]*6 + [Q(5,64)]*2 + [Q(1,32)]*2 + [zero]*6
        e = Q(1,64)
        A = (1-F*(e+sum(old)))/(1-F*V)
        x = [U*A]*6 + [U*A-Q(1,32)]*2 + [Q(1,32)]*2 + [zero]*6
        labels = ["cap-"]*6 + ["sell"]*2 + ["hold"]*2 + ["zero"]*6
        r = [Q(1,16)]*6 + [Q(1,64)-F]*2 + [Q(1,64)]*2 + [-Q(1,32)]*6
    elif name == "eight":
        old = [Q(1,8)] + [zero]*15
        e = Q(1,64)
        A = (1-F*(e+old[0]))/(1+F*(V-2*U))
        x = [U*A]*8 + [zero]*8
        labels = ["cap-"] + ["cap+"]*7 + ["zero"]*8
        r = [Q(1,32)]*8 + [-Q(1,32)]*8
    elif name == "inactive":
        old = [Q(1,8), Q(1,16), Q(31251,1000000)] + [zero]*13
        e = Q(15626,1000000)
        A = 1-F*(e+old[0]-old[1])
        x = [U*A]*2 + [old[2]] + [zero]*13
        labels = ["cap-", "cap+", "hold"] + ["zero"]*13
        r = [Q(1,16)]*2 + [zero] + [-Q(1,32)]*13
    else:
        raise ValueError(name)
    C.require(A == 1-F*(e+sum(abs(a-b) for a,b in zip(x, old))), (name,), "fixture budget")
    return old, e, (A, *x), labels, r


def request(name, model="B", nav=None) -> dict:
    if nav is None:
        nav = Q(1000000) if name == "inactive" else NAV
    old, e, _, _, r = profile(name)

    def date(i, day):
        return f"{2014+i//12}-{1+i%12:02}-{day:02}"

    spans = [[date(i, 1), date(i, 2), date(i+1, 2)] for i in range(60)]
    width = Q(1, 10**6) if name == "mixed" else Q(1, 25000)
    values = [[float(v-width), float(v), float(v+width)] for v in r]
    ranks = [[((2*((s//2 - j//2) % 30) + (s+j) % 2) + 0.5) / 60
              for j in range(16)] for s in range(60)]
    doc = dict(signal=DAY, ids=IDS.copy(), weight="1/60", forecasts={C.MODELS[model]: values},
               intervals=spans, training_dates=[spans[0][0], spans[-1][0]], last_train_exit=spans[-1][2],
               ranks=ranks)
    mats = K.scenarios.matrices((model, DAY), doc)
    quotes, holdings = [], []
    counts = [nav*t for t in [*old, e]]
    for sid, held in zip(IDS + [EXIT], counts, strict=True):
        C.require(held.denominator == 1, (name, sid), "fixture count")
        quotes.append(dict(signal=DAY, security_id=sid, active=str(int(sid != EXIT)),
                           signal_at_utc=DAY+"T23:00:00+00:00", next_session="2020-04-01", mark_usd="1"))
        holdings.append(dict(model=model, signal=DAY, security_id=sid, held_shares=str(held), mark_usd="1"))
    return dict(model=model, date=DAY, op="stage", forecast=doc, quotes=quotes, holdings=holdings,
                matrix_sha256={k: v["sha256"] for k, v in mats.items()},
                state=dict(model=model, signal=DAY, nav_usd=str(nav), settled_usd=str(nav - sum(counts)),
                           unsettled_usd="0", rights_usd="0"))


def barrier_shape(point, c):
    """Положительные числа только для проверки меток. Это не результат поиска"""
    with localcontext() as ctx:
        ctx.prec = 64
        def number(q):
            return D(q.numerator)/D(q.denominator)
        x = [number(v) if v else D("1e-20") for v in point[1:]]
        d = [abs(v-number(old))+D("1e-19") for v, old in zip(x, c)]
        return dict(primal=list(map(str, x)), auxiliary=list(map(str, d)))


def witness(name, task, mode):
    _, _, point, labels, _ = profile(name)
    key = task.key + mode
    matrix = task.matrices[mode[0]]
    R, c, e = K.scenarios.problem(IDS, task.positions, task.nav, matrix["rows"], mode[1])
    active = name != "inactive"
    if not active:
        A = 1-F*(e+c[0]-c[1])
        point = (A, U*A, U*A, c[2], *([Q()]*13))
    _, space = K.geometry.build(key, labels, active, c, e)
    center = space.coordinates(point)
    inverse = []
    if name == "sales":
        # Пара переставляет местами столбцы с одинаковой долей
        gross = [point[0]+K.geometry.dot(r, point[1:]) for r in R]
        slope = [row[7]-row[6] for row in R]
        C.require(space.free == (8,) and all(gross[i] == gross[i+1] and slope[i] == -slope[i+1]
                  for i in range(0, 60, 2)), key, "pair symmetry")
        curvature = sum((v/g)**2 for v,g in zip(slope,gross))/60
        C.require(curvature > 0, key, "positive curvature")
        inverse = [[str(1/curvature)]]
    candidate: dict = dict(interp=mode[0], current=mode[1], matrix_sha256=matrix["sha256"],
                     face=labels, total=active, center=list(map(str, center)), inverse=inverse,
                     **K.geometry.signature(space), **barrier_shape(point, c))
    with localcontext() as ctx:
        ctx.prec = 64
        def dec(v):
            return D(v.numerator)/D(v.denominator)
        declared = K.geometry.classify(key, list(map(D, candidate["primal"])),
                                       list(map(D, candidate["auxiliary"])), list(map(dec, c)), dec(e))
        C.require(declared == (labels, active), key, "classifier")
    K.verify.claimed_point(key, candidate, c, e)
    proof = K.proof.certify(key, IDS, R, c, e, candidate, matrix["sha256"])
    checked = K.verify.verify_one(task, mode, candidate, json.loads(C.encode(proof)))
    return candidate, checked


def staged(name, model="B", nav=None):
    req = request(name, model, nav)
    with TemporaryDirectory() as root:
        work = Path(root) / "work"
        plan = adapter.process(req, work)
        C.require(plan["status"] == "OK", ("stage",), str(plan.get("issues")))
        task = K.task.read_task(work, plan["files"]["plan.json"])
        refusal = adapter.process(dict(req, op="verify"), work)
        C.require(refusal["status"] == "STOP" and refusal["issues"][0]["reason"] == "NO_EXECUTION",
                  task.key, "expected refusal before execution")
        records = {m: witness(name, task, m) for m in C.MODES}
        return plan, refusal, task, records

def moving_capital():
    """Самостоятельный пример на рациональной матрице, без утверждения о лотах"""
    sides = [1]*8 + [-1] + [0]*7
    labels = ["cap+"]*7 + ["buy", "sell"] + ["zero"]*7
    A = 1/(1+F*Q(15,100))
    c = [A*Q(i,100) for i in [9]*7+[2,8]+[0]*7]
    e = A*Q(2,100)
    x = [A*Q(i,100) for i in [10]*7+[5,5]+[0]*7]
    key = ("B", DAY, "rational", "exact")
    _, space = K.geometry.build(key, labels, True, c, e)
    point = (A, *x)
    center = space.coordinates(point)
    d, = space.columns
    tau = F*(1+V*Q(1,100)+7*U*Q(1,250))
    r = [Q(1,100) + b + tau*s for b, s in zip([Q(1,250)]*7+[Q()]*9, sides)]
    rows = []
    for i in range(16):
        for sign in (-1, 1):
            t = [Q()]*16
            t[i] = Q(sign,200)
            den = 1-K.geometry.dot(t, x)
            rows.append([(u+A*b)/den for u, b in zip(r,t)])
    rows += [r]*28
    slope = [K.geometry.dot((1,*row),d)/K.geometry.dot((1,*row),point) for row in rows]
    C.require(sum(slope) == 0, key, "analytic cancellation")
    curvature = sum(v*v for v in slope)/60
    candidate = dict(face=labels, total=True, **K.geometry.signature(space),
                     center=list(map(str, center)), inverse=[[str(1/curvature)]])
    proof = K.proof.certify(key, IDS, rows, c, e, candidate, C.digest(C.encode(rows)))
    K.verify.audit_face(key, proof, c, e)
    return dict(column=d, capital_per_buy=d[0]/d[8], curvature=curvature,
                proof=proof, scope="CONTINUOUS_ONLY", lots="UNKNOWN")

def targets(task, records):
    return K.proof.targets(task.key, task.ids, task.positions, task.nav,
                           {mode: r[1] for mode, r in records.items()})


def refusals(task, records, lots):
    """Подмены в независимых копиях доказательств, без имитации исполнения"""
    from copy import deepcopy
    mode = C.MODES[0]
    rows = []

    def refuse(test, callback, status="STOP"):
        try:
            callback()
        except C.Reject as exc:
            body = exc.body
            C.require(body["status"] == status, (test,), "unexpected refusal")
            rows.append(dict(test=test, status=status, key="/".join(map(str, body["key"])),
                             reason=body["reason"]))
        else:
            raise AssertionError(test)

    for test in ("side", "dimension", "bound", "capital", "multiplier", "digest"):
        candidate, p = deepcopy(records[mode])
        if test == "side":
            candidate["face"][7] = "sell"
            p["face"][7] = "sell"
        elif test == "dimension":
            candidate["dimension"] = p["dimension"] = p["dimension"] + 1
        elif test == "bound":
            p["x"][7][1] += Q(1,10**24)
        elif test == "capital":
            p["A"] = (Q(1), Q(1))
        elif test == "multiplier":
            p["beta"][0] = (-1,-1)
        elif test == "digest":
            candidate["matrix_sha256"] = p["matrix_sha256"] = "0"*64
        refuse(test, lambda: K.verify.verify_one(task, mode, candidate, p))
    refuse("three_modes", lambda: targets(task, dict(list(records.items())[:3])), "UNKNOWN")
    with TemporaryDirectory() as folder:
        path = Path(folder)/"targets.csv"
        path.write_bytes(C.table(C.TARGET, lots))
        K.verify.verify_targets(task, path, lots)
        changed = deepcopy(lots)
        changed[7]["target_shares"] += 1
        path.write_bytes(C.table(C.TARGET, changed))
        refuse("lot", lambda: K.verify.verify_targets(task, path, lots))
    return rows
