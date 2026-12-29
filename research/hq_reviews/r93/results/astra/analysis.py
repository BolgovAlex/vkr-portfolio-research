"""Первые срезы H и B и независимая проба второго сигнала без траекторий"""

from copy import deepcopy
from fractions import Fraction as Q
import json

import decision as d


BASE = "e16f714971df067268e9d08d941ba39650f3692f"
BP = 10_000


def cases():
    probe = d.load("_astra93_probe", d.R92 / "probe.py")
    for year in ("2019", "2021"):
        data = json.loads(d.read_checked(d.R93 / "shared" / f"control_{year}.json"))
        dates = sorted(data["signals"])
        if (data["label"], data["year"], dates[0]) != ("SYNTHETIC", year, d.core.START[year]):
            raise ValueError(year)
        for model in ("H", "B"):
            previous = []
            for ordinal, signal in enumerate(dates[:2], 1):
                month = data["signals"][signal]
                book = probe.isolated_account(model, signal, previous, month["marks_cents"])
                req = d.kit.decision(year, model, signal, month, data["template"], book)
                yield ordinal, req
                previous = month["active"]


def key(req):
    return {k: req[k] for k in ("year", "signal", "model")}


def thresholds(returns):
    """Гармоническая граница на подвижном потолке и арифметическая на входе"""
    if len(returns) != 60 or min(returns) <= -10:
        raise ValueError("axis scenarios")
    h = sum(1/(10+r) for r in returns)/60
    cap = 1/h - 10
    zero = sum(returns)/60
    if not (0 < cap < zero and (10+min(returns))/(10+zero) >= d.FLOOR):
        raise ValueError("axis domain")
    return cap, zero


def tariffs(req, answer):
    matrices = d.core.scenarios.matrices((req["model"], req["signal"]), req["forecast"])
    for interp, matrix in matrices.items():
        p = answer["proof"][interp+"/exact"]
        sid = p["security_id"]
        column = req["active"].index(sid)
        r = [Q(row[column]) for row in matrix["rows"]]
        cap, zero = thresholds(r)
        # Отдельная связь между производной из свидетельства и двумя границами
        slope = (10 + d.F)*(cap-d.F)/(10+cap)
        if matrix["sha256"] != p["matrix_sha256"] or any(
            Q(answer["proof"][interp+"/"+current]["derivative"]) != slope
            for current in ("exact", "binary64")
        ):
            raise ValueError("boundary identity")
        yield dict(**key(req), interp=interp, security_id=sid, matrix_sha256=matrix["sha256"],
                   r_min=str(min(r)), r_max=str(max(r)), floor_until_zero=str((10+min(r))/(10+zero)),
                   derivative_zero_at_3bp=str(zero-d.F), derivative_cap_at_3bp_approx=f"{slope:.18f}",
                   cap_bp=str(BP*cap), zero_bp=str(BP*zero), gap_bp=str(BP*(zero-cap)),
                   cap_bp_approx=f"{BP*cap:.20f}", zero_bp_approx=f"{BP*zero:.20f}",
                   zero_minus_11_bp=str(BP*zero-11))


def opening_row(req, answer, mode):
    p = answer["proof"][mode]
    sid = p["security_id"]
    nav = req["account"]["nav_micro"]
    price = req["marks_cents"][sid]
    money = nav * Q(p["x"])
    n = answer["targets"][sid]["shares"]
    return dict(**key(req), mode=mode, request_sha256=answer["request_sha256"],
                matrix_sha256=p["matrix_sha256"], ordinal=p["ordinal"], security_id=sid,
                price_cents=price, nav_micro=nav, capital=p["capital"], x=p["x"],
                fee_micro=str(nav*Q(p["fee"])), target_micro=str(money),
                units=p["units"], shares=n, rule=answer["targets"][sid]["rule"],
                down=p["down"], up=p["up"], down_micro=str(money - n*price*10_000),
                up_micro=str((n+1)*price*10_000 - money), adverse=p["adverse"],
                negative=p["negative"], min_row=p["min_row"], min_gross=p["min_gross"],
                other_max=p["other_max"], derivative_approx=f"{Q(p['derivative']):.18f}")


def later_row(req, answer, mode):
    p = answer["proof"][mode]
    stock = req["account"]["stock"]
    out, = set(stock) - set(req["active"])
    positive = {k: t["shares"] for k, t in answer["targets"].items() if t["shares"]}
    return dict(**key(req), mode=mode, request_sha256=answer["request_sha256"],
                matrix_sha256=p["matrix_sha256"], nav_micro=req["account"]["nav_micro"],
                A=p["A"], min_gross=p["min_gross"], exit_code=out,
                held=stock[out], exit_shares=answer["targets"][out]["shares"],
                positive_targets=json.dumps(positive, sort_keys=True, separators=(",", ":")))


def challenges(req, answer):
    """Искажения фиксированного входа и ответа оставляют цены неизменными"""
    for name in ("target", "derivative", "order", "proof_date", "forecast", "missing_mode"):
        source, result = deepcopy(req), deepcopy(answer)
        record = result["proof"]["separate/exact"]
        if name == "target":
            result["targets"][record["security_id"]]["shares"] += 1
        elif name == "derivative":
            record["derivative"] = str(-Q(record["derivative"]))
        elif name == "order":
            ids = source["active"]
            ids[0], ids[-1] = ids[-1], ids[0]
            source["forecast"]["ids"] = ids.copy()
        elif name == "proof_date":
            record["signal"] = req["next_session"]
        elif name == "forecast":
            method = d.kit.METHOD[req["model"]]
            source["forecast"]["forecasts"][method][record["ordinal"]-1][1] = 0.001
        else:
            del result["proof"]["once/binary64"]
        check = d.verify(source, result)
        yield dict(**key(req), change=name, **check)


def analyze(samples):
    proofs, first, second, fees, challenges_out = [], [], [], [], []
    for ordinal, req in samples:
        answer = d.process(req)
        check = d.verify(req, answer) if answer["status"] == "OK" else answer
        result = dict(**key(req), ordinal=ordinal, status=check["status"], answer=answer)
        if check["status"] != "OK":
            result.update(issues=check["issues"], account=req["account"])
        elif ordinal == 1:
            first.extend(opening_row(req, answer, m) for m in d.MODES)
            fees.extend(tariffs(req, answer))
            challenges_out.extend(challenges(req, answer))
        else:
            second.extend(later_row(req, answer, m) for m in d.MODES)
        proofs.append(result)
    return proofs, first, second, fees, challenges_out


def summary(proofs, first, second, fees, checks):
    issues = [{**key(t), "issues": t["issues"], "status": t["status"]}
              for t in proofs if t["status"] != "OK"]
    counts = {s: sum(t["status"] == s for t in proofs) for s in ("OK", "UNKNOWN", "STOP")}
    controls = {s: sum(t["status"] == s for t in checks) for s in ("OK", "UNKNOWN", "STOP")}
    failed = [t for t in checks if t["status"] != ("UNKNOWN" if t["change"] == "missing_mode" else "STOP")]
    status = "STOP" if counts["STOP"] or failed else "UNKNOWN" if counts["UNKNOWN"] else "OK"
    starts = [{k: row[k] for k in ("year", "signal", "model", "security_id", "price_cents", "x",
                                    "target_micro", "shares", "down", "up", "negative", "adverse",
                                    "min_gross", "derivative_approx")}
              for row in first if row["mode"] == "separate/exact"]
    return dict(base=BASE, manifest=d.MANIFEST, scope="SYNTHETIC_ZZ_ISOLATED", fee_bp=3,
                status=status, counts=counts, issues=issues, challenges=controls, unexpected=failed,
                opening_proofs=len(first), second_proofs=len(second), starts=starts,
                boundaries=[{k: row[k] for k in ("year", "signal", "model", "interp",
                                                  "cap_bp_approx", "zero_bp_approx")} for row in fees],
                market="NOT_GRANTED", annual_outcome="UNKNOWN")
