"""Независимые пробы. Для сравнения с 10 USD меняется только делитель"""

from collections import Counter
from fractions import Fraction as Q
import json

import decision as d


MODES = tuple("/".join(pair) for pair in d.core.MODES)
REF = "separate/exact"
TEN = 10_000_000
ACTIONS = ("BUY", "SELL", "HOLD", "ZERO", "EXIT")


def cases():
    probe = d.load("_astra92_probe", d.R92 / "probe.py")
    for year in ("2019", "2021"):
        case = json.loads(d.read_checked(d.R92 / "shared" / f"control_{year}.json"))
        if case["year"] != year or case["label"] != "SYNTHETIC" or len(case["signals"]) != 12:
            raise ValueError(year)
        for model in ("H", "B"):
            previous = []
            for signal, month in sorted(case["signals"].items()):
                account = probe.isolated_account(model, signal, previous, month["marks_cents"])
                yield d.kit.decision(year, model, signal, month, case["template"], account)
                previous = month["active"]


def key(req):
    return {k: req[k] for k in ("year", "model", "signal")}


def row_data(req, answer, mode):
    proof = answer["proof"][mode]
    book = req["account"]
    for sid, target in answer["targets"].items():
        held = book["stock"].get(sid, 0)
        price = req["marks_cents"][sid] * 10_000
        if sid in req["active"]:
            j = req["active"].index(sid)
            x = Q(proof["x"][j])
            bound = "CAP" if j+1 in proof["cap"] else "LOWER"
            action = {-1: "SELL", 1: "BUY", 0: "HOLD" if held else "ZERO"}[proof["z"][j]]
        else:
            x, bound, action = Q(0), "OUT", "EXIT"
        value = x * book["nav_micro"]
        units = value / price
        lower = int(units)
        down, up = units - lower, lower + 1 - units
        if units != Q(proof["units"][sid]):
            raise ValueError("units")
        row = dict(**key(req), mode=mode, security_id=sid, bound=bound, action=action,
                   held=held, price_cents=price // 10_000, x=str(x), target_micro=str(value),
                   units=str(units), lower=lower, upper_open=lower+1,
                   down=str(down), up=str(up), nearest=str(min(down, up)),
                   rule=target["rule"], shares=target["shares"],
                   shares_10=None, delta_shares=None, delta_micro=None)
        if value > 0:
            alternative = value // TEN
            diff = alternative - target["shares"]
            row.update(shares_10=alternative, delta_shares=diff, delta_micro=diff * price)
        yield row


def totals(rows):
    pos = [r for r in rows if r["delta_shares"] is not None]
    counts = Counter(r["action"] for r in rows)
    down = sum(r["delta_shares"] < 0 for r in pos)
    up = sum(r["delta_shares"] > 0 for r in pos)
    return dict(codes=len(rows), **{a.lower(): counts[a] for a in ACTIONS}, positive=len(pos),
                changed=down + up, fewer=down, more=up, same=len(pos) - down - up,
                abs_micro=sum(abs(r["delta_micro"]) for r in pos),
                signed_micro=sum(r["delta_micro"] for r in pos))


def details(rows):
    pos = [r for r in rows if r["delta_shares"] is not None]
    if not pos:
        return {}
    return {
        "largest_usd": max(pos, key=lambda r: abs(r["delta_micro"])),
        "largest_shares": max(pos, key=lambda r: abs(r["delta_shares"])),
        "minimum": min(pos, key=lambda r: r["delta_shares"]),
        "maximum": max(pos, key=lambda r: r["delta_shares"]),
        "nearest": min(pos, key=lambda r: Q(r["nearest"])),
    }


def describe(req, answer, mode, rows):
    proof = answer["proof"][mode]
    net = Q(proof["A"]) * req["account"]["nav_micro"]
    which = details(rows)
    money, lots, closest = (which[name] for name in ("largest_usd", "largest_shares", "nearest"))
    return dict(**key(req), mode=mode, request_sha256=answer["request_sha256"],
                matrix_sha256=proof["matrix_sha256"], nav_micro=req["account"]["nav_micro"],
                A=proof["A"], turnover=proof["T"], capital_micro=str(net),
                fee_micro=str(req["account"]["nav_micro"] - net),
                margin=str(min(map(Q, proof["margins"]))), min_gross=proof["min_gross"],
                **totals(rows), exits=",".join(r["security_id"] for r in rows if r["action"] == "EXIT"),
                min_delta=which["minimum"]["delta_shares"], max_delta=which["maximum"]["delta_shares"],
                lots_code=lots["security_id"], extreme_shares=lots["delta_shares"],
                money_code=money["security_id"], extreme_micro=money["delta_micro"],
                near_code=closest["security_id"], nearest=closest["nearest"])


def evaluate(requests):
    evidence, rows, signals = [], [], []
    for req in requests:
        answer = d.process(req)
        check = d.verify(req, answer) if answer["status"] == "OK" else answer
        result = dict(**key(req), status=check["status"], answer=answer)
        if check["status"] == "OK":
            for mode in MODES:
                block = list(row_data(req, answer, mode))
                signals.append(describe(req, answer, mode, block))
                rows.extend(block)
        else:
            result.update(issues=check["issues"], account=req["account"])
        evidence.append(result)
    return evidence, rows, signals


def summary(evidence, rows, signals) -> dict:
    counts = Counter(t["status"] for t in evidence)
    ref = [r for r in rows if r["mode"] == REF]
    reference = [s for s in signals if s["mode"] == REF]
    by_book = []
    for year in ("2019", "2021"):
        for model in ("H", "B"):
            block = [r for r in ref if (r["year"], r["model"]) == (year, model)]
            if block:
                by_book.append(dict(year=year, model=model, **totals(block)))
    diagnostics = {}
    if ref:
        ids = ("year", "model", "signal", "security_id")
        compare = ("shares", "rule", "action", "shares_10", "delta_micro")
        fingerprints = {tuple(r[k] for k in ids+compare) for r in rows}
        near = details(rows)["nearest"]
        diagnostics = dict(
            all_modes_agree=len(fingerprints) == len(ref), nearest_any_mode=near,
            minimum_margin=str(min(Q(s["margin"]) for s in signals)),
            minimum_gross=str(min(Q(s["min_gross"]) for s in signals)),
            reference_totals=totals(ref), by_book=by_book, **details(ref),
            largest_signal=max(reference, key=lambda s: s["abs_micro"]),
            smallest_signal=min(reference, key=lambda s: s["abs_micro"]),
            mass_at_ten=sum(r["price_cents"] == 1000 and r["delta_shares"] is not None for r in ref),
            unchanged_off_ten=[r for r in ref if r["price_cents"] != 1000 and r["delta_shares"] == 0],
            capital_min=str(min(Q(s["capital_micro"]) for s in reference)),
            capital_max=str(max(Q(s["capital_micro"]) for s in reference)),
        )
    return dict(base="45da48ac303cf52d4e5d027746779ead123d7046", manifest=d.MANIFEST,
                scope="US_SYNTHETIC_ZZ_ISOLATED", reference=REF, modes=MODES,
                status="STOP" if counts["STOP"] else "UNKNOWN" if counts["UNKNOWN"] else "OK",
                counts={s: counts[s] for s in ("OK", "UNKNOWN", "STOP")},
                requests=len(evidence), confirmed_modes=len(signals),
                issues=[{**key(t), "status": t["status"], "issues": t["issues"]}
                        for t in evidence if t["status"] != "OK"],
                market="NOT_GRANTED", annual_result="UNKNOWN", **diagnostics)
