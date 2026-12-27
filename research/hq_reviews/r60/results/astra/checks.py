"""Достаточные условия в точных дробях, затем сопоставление со штатным сертификатором"""
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from math import floor

from design import F, U, V, NAV, MODES, matrix


def ensure(ok, key):
    if not ok:
        raise ValueError(key)


def down(v):
    """Десятичная нижняя граница, точные знаки проверяются до форматирования"""
    scale = 10**20
    n = v.numerator * scale // v.denominator
    whole, rest = divmod(abs(n), scale)
    return ("-" if n < 0 else "") + f"{whole}.{rest:020}"


def rank_margin(R):
    differences = [[a-b for a, b in zip(row, prev, strict=True)] for prev, row in zip(R[:16], R[1:17])]
    result = min(2*abs(row[j])-sum(map(abs, row)) for j, row in enumerate(differences))
    ensure(len(differences) == 16 and result > 0, "diagonal dominance")
    return result


def analytic(model: str, R: list[list[Q]], c: list[Q]):
    """Явное решение выбранной заранее задачи. Индексы здесь начинаются с нуля"""
    is_h = model == "H"
    caps = range(7 if is_h else 8)
    zeros = range(9 if is_h else 8, 16)
    old = c[7] if is_h else Q(0)
    ensure(sum(c) == old and (old > 0) == is_h, "initial weights")
    A = (1+F*old)/(1+F*V)
    x = [U*A]*len(caps) + ([old, U*A-old] if is_h else []) + [Q(0)]*len(zeros)
    T = sum(abs(v-w) for v, w in zip(x, c, strict=True))
    ensure(A == 1-F*T and T == V*A-old and A > 0 and sum(x) == V*A, "turnover or total")
    ensure(all(0 <= v <= U*A for v in x), "weights")
    ensure(all(x[i] > c[i] for i in caps), "increase to cap")
    if is_h:
        ensure(0 < x[7] < U*A and 0 < x[8] < U*A, "hold and interior")
    gross = [A + sum((r*v for r, v in zip(row, x, strict=True)), Q()) for row in R]
    ensure(all(r >= -1 for row in R for r in row) and min(gross) > 1, "positive gain")
    q = sum((Q(1)/G for G in gross), Q())/60
    g = [sum((r/G for r, G in zip(col, gross, strict=True)), Q())/60 for col in zip(*R)]
    h = F*(q + U*sum(g[i] for i in caps) + (U*g[8] if is_h else 0))/(1+F*V)
    window = None
    if is_h:
        lam = g[8] - h
    else:
        left = max(Q(0), max(g[i]-h for i in zeros))
        right = min(g[i]-h for i in caps)
        ensure(left < right, "dual window")
        window = right-left
        lam = (left+right)/2
    ensure(h > 0 and lam > 0, "strict dual")
    alpha, beta, z = [Q(0)]*16, [Q(0)]*16, [Q(1)]*16
    for i in caps:
        beta[i] = g[i]-lam-h
    for i in zeros:
        alpha[i] = lam+h-g[i]
    if is_h:
        z[7] = (g[7]-lam)/h
        ensure(abs(z[7]) < 1 and x[7] == c[7], "strict hold")
    ensure(min(beta[i] for i in caps) > 0 and min(alpha[i] for i in zeros) > 0, "dual signs")
    ensure(h == F*(q+V*lam+U*sum(beta)), "turnover derivative")
    for j in range(16):
        ensure(alpha[j]*x[j] == beta[j]*(U*A-x[j]) == 0, ("complementarity", j))
        ensure(abs(z[j]) <= 1 and z[j]*(x[j]-c[j]) == abs(x[j]-c[j]), ("subgradient", j))
        ensure(g[j]-lam-beta[j]+alpha[j]-h*z[j] == 0, ("stationarity", j))
    with localcontext() as ctx:
        ctx.prec = 40
        utility = sum((Decimal(v.numerator)/v.denominator).ln() for v in gross)/60
    metrics = dict(A=str(A), turnover=str(T), fee=str(1-A), sum_slack="0", lambda_lo=down(lam),
                   h_lo=down(h), hold_margin_lo=down(h-abs(g[7]-lam)) if is_h else "NA",
                   dual_window_width_lo=down(window) if window is not None else "NA",
                   cap_dual_min_lo=down(min(beta[i] for i in caps)),
                   zero_dual_min_lo=down(min(alpha[i] for i in zeros)),
                   min_nonbinding_slack_lo=down(min(v for w in x for v in (w, U*A-w) if v > 0)),
                   gross_min_lo=down(min(gross)), gain_min_lo=down(min(gross)-1), mean_log_approx=str(utility))
    return x, metrics


def certify_case(req, K):
    model, doc = req["model"], req["forecast"]
    key = model, req["date"]
    ids = doc["ids"]
    ensure([r["security_id"] for r in req["holdings"]] == ids == [r["security_id"] for r in req["quotes"]],
           "ids")
    positions = {r["security_id"]: (int(r["held_shares"]), Q(r["mark_usd"])) for r in req["holdings"]}
    nav = Q(req["state"]["nav_usd"])
    ensure(all(p == Q(q["mark_usd"]) for (_, p), q in zip(positions.values(), req["quotes"], strict=True)),
           "prices")
    ensure(nav == NAV and sum(n*p for n, p in positions.values()) +
           sum(Q(req["state"][f]) for f in ("settled_usd", "unsettled_usd", "rights_usd")) == nav, "balance")
    raw = [n*p/nav for n, p in positions.values()]
    official = K.task.forecast(key, doc, req["matrix_sha256"])
    fixed = (["cap+"]*7 + ["hold", "buy"] + ["zero"]*7 if model == "H"
             else ["cap+"]*8 + ["zero"]*8)
    proofs, result, lots, targets = {}, [], [], {}
    for mode in MODES:
        interp, current = mode
        rows, sha = matrix(doc, interp)
        ensure(sha == official[interp]["sha256"] and rows == official[interp]["rows"], (key, mode, "matrix"))
        R = [[Q(v) for v in row] for row in rows]
        margin = rank_margin(R)
        c = raw if current == "exact" else [Q(float(v)) for v in raw]
        x, metrics = analytic(model, R, c)
        # Размерность свободной части равна нулю, в файлы исполнения ничего не записывается
        proof = K.proof.certify(key+mode, ids, R, c, Q(0), dict(face=fixed, center=[], inverse=[]), sha)
        ensure(proof["dimension"] == 0 and proof["x"] == [[v, v] for v in x] and
               len(proof["rank_pivots"]) == 16, (key, mode, "R59 proof"))
        proofs[mode] = proof
        gaps = []
        for j, (sid, (n, price)) in enumerate(positions.items()):
            val = x[j]*nav/price
            hold = fixed[j] == "hold"
            count = n if hold else floor(val)
            target = dict(rule="HOLD" if hold else "CELL", shares=count)
            ensure(targets.setdefault(sid, target) == target, (key, sid, "different lot"))
            if not hold and x[j] > 0:
                gaps.append(min(val-count, count+1-val))
            lots.append(dict(model=model, interp=interp, current=current, security_id=sid, face=fixed[j],
                             held=n, price=str(price), c=str(c[j]), x=str(x[j]), continuous=str(val),
                             continuous_lo=down(val), floor=floor(val), rule=target["rule"], shares=count,
                             distance_down=str(val-count) if not hold else "NA",
                             distance_up=str(count+1-val) if not hold else "NA",
                             deviation_from_held=str(val-n) if hold else "NA"))
        ensure(min(gaps) > 0, "positive CELL at integer")
        result.append(dict(model=model, interp=interp, current=current, sha256=sha, affine_rank=16,
                           diagonal_margin_lo=down(margin), positive_cell_gap_lo=down(min(gaps)),
                           **metrics, analytic="PASS", r59_math="PASS"))
    standard = K.proof.targets(key, ids, positions, nav, proofs)
    actual = {r["security_id"]: dict(shares=r["target_shares"], rule=r["rule_status"]) for r in standard}
    compare(actual, targets)
    return targets, result, lots


def compare(actual, oracle):
    ensure(type(actual) is dict and actual.keys() == oracle.keys(), "target ids")
    for sid, item in actual.items():
        ensure(type(item) is dict and type(item.get("shares")) is int and item == oracle[sid], sid)
