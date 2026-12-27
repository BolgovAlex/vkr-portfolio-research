"""Аналитические свидетельства на вымышленных числах, без вызова поиска"""
from fractions import Fraction as Q
import struct
from tempfile import TemporaryDirectory
from pathlib import Path

import adapter

K = adapter.kernel
C = K.common
IDS = [f"TEST.{i:02}" for i in range(16)]
EXIT = "TEST.EXIT"
DAY = "2020-03-31"
NAV = Q(2**20)
F, U, V = C.FEE, C.U, C.V


def symmetric(d) -> dict:
    """Ровно шесть равноправных внутренних покупок и d снижений среди четырех потолков"""
    key = ("TEST", "symmetric", d)
    C.require(d in (0, 1, 2, 4), key, "example")
    face = ["cap+"] * (4-d) + ["cap-"] * d + ["buy"] * 6 + ["hold"] * 2 + ["zero"] * 4
    c = [Q(1, 32)] * (4-d) + [Q(1, 8)] * d + [Q(1, 64)] * 6 + [Q(1, 32)] * 2 + [Q(1, 64)] + [Q()] * 3
    e = Q(1, 64)
    positions = {sid: (int(old * NAV), Q(1)) for sid, old in zip(IDS + [EXIT], c + [e], strict=True)}
    # Константа (-16 + 10d)/64 получена раскрытием абсолютных изменений этих позиций
    a = Q(-16 + 10*d, 64)
    b = Q(4-d, 5)
    capital = (1 - F*a) / (1 + F*b)
    buy = (Q(2, 5)*capital - Q(1, 16)) / 6
    x = [U*capital] * 4 + [buy] * 6 + c[10:12] + [Q()] * 4
    # В 16 строках по одной добавке, в оставшихся 44 нет добавок
    base = [Q(1, 16)] * 4 + [Q(1, 64)] * 6 + [Q(251, 16384)] * 2 + [Q(-1, 32)] * 4
    eps = Q(1, 256)
    matrix = [[v + eps * (s == i) for i, v in enumerate(base)] for s in range(60)]
    sha = C.digest(struct.pack("<960d", *(float(v) for row in matrix for v in row)))
    gross_buy = capital + sum(z*r for z, r in zip(x, base)) + eps*buy
    factor = 60 * (gross_buy/eps)**2
    inverse = [[str(factor * (int(i == j) - Q(1, 6))) for i in range(5)] for j in range(5)]
    candidate = dict(face=face, center=[str(buy)] * 5, inverse=inverse)
    return dict(c=c, e=e, positions=positions, matrix=matrix, sha=sha, candidate=candidate,
                capital=capital, x=x, a=a, b=b, gross_buy=gross_buy, eps=eps)


def compare_basis(key, labels, c, e):
    buys, A, fixed = C.face_basis(key, labels, c, e)
    _, _, others, capital, anchors = K.proof.geometry(key, labels, c, e)
    C.require((buys, A, fixed) == (others, capital, anchors), key, "independent bases disagree")
    return A


def certify_symmetric(d) -> tuple[dict, dict, list]:
    case = symmetric(d)
    candidate, R = case["candidate"], case["matrix"]
    c, e, A = case["c"], case["e"], case["capital"]
    key = ("H", DAY)
    proofs = {}
    for mode in C.MODES:
        where = key + mode
        matrix, old, exit_weight = K.scenarios.problem(IDS, case["positions"], NAV, R, mode[1])
        C.require((old, exit_weight) == (c, e), where, "dyadic data")
        check = compare_basis(where, candidate["face"], old, exit_weight)
        C.require(check == A, where, "analytical capital")
        proof = K.proof.certify(where, IDS, matrix, old, exit_weight, candidate, case["sha"])
        K.verify.audit_face(where, proof, old, exit_weight)
        C.require(all((l+r)/2 == x for (l, r), x in zip(proof["x"], case["x"], strict=True)),
                  where, "analytical center")
        proofs[mode] = proof
    targets = K.proof.targets(key, IDS, case["positions"], NAV, proofs)
    # Ошибка фиктивного знака плюс, только для сравнения на вымышленном состоянии
    old_A = (1 - F*(case["a"] - Q(d, 4))) / (1 + F*V)
    old_buy = (Q(2, 5)*old_A - Q(1, 16)) / 6
    old_x = [U*old_A] * 4 + [old_buy] * 6 + c[10:12] + [Q()] * 4
    residual = old_A - (1 - F * (e + sum(abs(v-w) for v, w in zip(old_x, c))))
    C.require(old_A - A == 2*F*d*(Q(1, 8)-U*A)/(1+F*V), key, "counterexample identity")
    C.require((d == 0) == (residual == 0), key, "counterexample")
    sample = proofs[C.MODES[0]]
    summary = dict(reductions=d, cap_buys=4-d, interior=6, holds=2, zeros=4, exits=1,
                   dimension=sample["dimension"], a=case["a"], b=case["b"], A=A, T=sample["T"],
                   fee_usd=NAV*(1-A), wrong_A=old_A, wrong_residual=residual,
                   overstatement_usd=NAV*(old_A-A), cap_shares=targets[0]["target_shares"],
                   wrong_floor=int(NAV*U*old_A), buy_shares=targets[4]["target_shares"],
                   modes=len(proofs), status="OK")
    return summary, proofs, targets


def request(n) -> dict:
    """Вход с n внутренними покупками. В каждой паре сценариев столбцы меняются местами"""
    C.require(n in (0, 1, 2), ("TEST",), "toy size")
    model = "H" if n else "B"
    def date(i, day):
        return f"{2014+i//12}-{1+i%12:02}-{day:02}"

    spans = [[date(i, 1), date(i, 2), date(i+1, 2)] for i in range(60)]
    centers = [0.0625] * (8-n) + [0.015625] * n + [0.015325] * n + [-0.03125] * (8-n)
    values = [[x - 0.00004, x, x + 0.00004] for x in centers]
    ranks = [[((2*((s//2 - j//2) % 30) + (s+j) % 2) + 0.5) / 60
              for j in range(16)] for s in range(60)]
    doc = dict(signal=DAY, ids=IDS.copy(), weight="1/60", forecasts={C.MODELS[model]: values},
               intervals=spans, training_dates=[spans[0][0], spans[-1][0]], last_train_exit=spans[-1][2],
               ranks=ranks)
    mats = K.scenarios.matrices((model, DAY), doc)
    quotes, holdings = [], []
    counts = [131072] + [0] * 7 + [32768] * n + [0] * (7-n) + [16384, 16384]
    for sid, held in zip(IDS + [EXIT], counts, strict=True):
        quotes.append(dict(signal=DAY, security_id=sid, active=str(int(sid != EXIT)),
                           signal_at_utc=DAY+"T23:00:00+00:00", next_session="2020-04-01", mark_usd="1"))
        holdings.append(dict(model=model, signal=DAY, security_id=sid, held_shares=str(held), mark_usd="1"))
    return dict(model=model, date=DAY, op="stage", forecast=doc, quotes=quotes, holdings=holdings,
                matrix_sha256={k: v["sha256"] for k, v in mats.items()},
                state=dict(model=model, signal=DAY, nav_usd=str(NAV), settled_usd=str(NAV - sum(counts)),
                           unsettled_usd="0", rights_usd="0"))


def exact_witness(task, n, mode) -> tuple[dict, dict, list]:
    """Один фиксированный кандидат из симметрии, без перебора и уточнения"""
    key = task.key + mode
    matrix = task.matrices[mode[0]]
    R, c, e = K.scenarios.problem(IDS, task.positions, task.nav, matrix["rows"], mode[1])
    face = ["cap-"] + ["cap+"] * (7-n) + ["buy"] * n + ["hold"] * n + ["zero"] * (8-n)
    A = (1 - F*Q(10-2*n, 64)) / (1 + F*Q(3, 5))
    C.require(compare_basis(key, face, c, e) == A, key, "wrong base")
    x = [U*A] * (8-n) + [U*A - Q(1, 32)] * n + [Q(1, 32)] * n + [Q()] * (8-n)
    center, inverse = [], []
    if n == 2:
        # Парная перестановка дает точное равенство градиентов при x6 = x7
        G = [A + sum(r*v for r, v in zip(row, x)) for row in R]
        slope = [row[6] - row[7] for row in R]
        C.require(all(G[i] == G[i+1] and slope[i] == -slope[i+1] for i in range(0, 60, 2)),
                  key, "pair symmetry")
        curvature = sum((v/g)**2 for v, g in zip(slope, G)) / 60
        C.require(curvature > 0, key, "positive curvature")
        center, inverse = [str(x[6])], [[str(1/curvature)]]
    candidate = dict(interp=mode[0], current=mode[1], matrix_sha256=matrix["sha256"],
                     face=face, center=center, inverse=inverse)
    proof = K.proof.certify(key, IDS, R, c, e, candidate, matrix["sha256"])
    K.verify.audit_face(key, proof, c, e)
    return candidate, proof, x


def staged(n):
    req = request(n)
    with TemporaryDirectory() as root:
        work = Path(root) / "work"
        plan = adapter.process(req, work)
        C.require(plan["status"] == "OK", ("stage",), str(plan.get("issues")))
        task = K.task.read_task(work, plan["files"]["plan.json"])
        refusal = adapter.process(dict(req, op="verify"), work)
        C.require(refusal["status"] == "STOP" and refusal["issues"][0]["reason"] == "NO_EXECUTION",
                  task.key, "expected refusal before execution")
        proofs = {m: exact_witness(task, n, m)[1] for m in C.MODES}
        targets = K.proof.targets(task.key, task.ids, task.positions, task.nav, proofs)
        return plan, refusal, proofs, targets
