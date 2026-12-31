"""Сопоставимые среднемесячные оценки на заранее заданных участках"""

from math import fsum, isclose, log

import numpy as np
from r134 import feed
from .diagnosis import BP, LEVELS, MODELS, WEIGHTS, BOOKS, UNKNOWN, require

PERIODS = ("STRICT", "LATE", "ALL")
TOL = 1e-12
ANCHOR = (1, 4, 7)
OTHER = tuple(i for i in range(9) if i not in ANCHOR)
GROUPS: dict[str, tuple[int, ...]] = {str(round(p*100)): (i,) for i,p in enumerate(LEVELS)}
GROUPS.update(THREE=ANCHOR, OTHER_SIX=OTHER, NINE=tuple(range(9)))


def scopes(rows):
    strict = [r for r in rows if r["end"] <= feed.STRICT_END]
    active = [r for r in strict if r["n"]]
    return dict(signals=len(rows), ready=sum(r["n"]>0 for r in rows),
                strict_signals=len(strict), strict_ready=len(active),
                evaluated=len({r["day"] for r in active if r["scores"]["EQUAL"]["status"]=="OK"}))


def mean(values):
    return fsum(values)/len(values) if values else None


def mass_table(period, active, weight) -> dict:
    values = [r["scores"][weight] for r in active]
    shares = [v["missing_share"] for v in values if v["missing_share"] is not None]
    used = sum(v["status"]=="OK" for v in values)
    return dict(period=period, weight=weight, status="OK" if used else UNKNOWN,
                ready=len(active), used=used, unknown_dates=len(active)-used,
                rows=sum(r["n"] for r in active), known_rows=sum(r["observed"] for r in active),
                positive_known=sum(v["positive"] for v in values),
                zero_total=len(active)-len(shares), positive_unknown=sum(v["missing"]>0 for v in values),
                total_mass=fsum(v["total"] for v in values),
                known_mass=fsum(v["known"] for v in values),
                unknown_mass=fsum(v["missing"] for v in values),
                mean_missing_share=mean(shares))


def quality(period, active, weight):
    sample = [r["scores"][weight] for r in active if r["scores"][weight]["status"]=="OK"]
    loss = np.mean([r["loss"] for r in sample], axis=0)*BP if sample else None
    hits = np.mean([r["hits"] for r in sample], axis=0) if sample else None
    error = (hits-LEVELS)*100 if hits is not None else None
    saving = np.mean([r["saving"] for r in sample], axis=0)*BP if sample else None
    for level, subset in GROUPS.items():
        out: dict = dict(period=period, weight=weight, level=level, months=len(sample),
                         status="OK" if sample else UNKNOWN)
        for i, method in enumerate(MODELS):
            out[method+"_bp"] = float(loss[i,list(subset)].mean()) if loss is not None else None
            out[method+"_hit"] = float(hits[i,subset[0]]) if hits is not None and len(subset)==1 else None
            out[method+"_error_pp"] = float(error[i,subset[0]]) if error is not None and len(subset)==1 else None
            out[method+"_mae_pp"] = float(abs(error[i,list(subset)]).mean()) if error is not None else None
        for left, right in (("B","H"),("MID","H"),("MID","B")):
            out[f"{left}_minus_{right}_bp"] = out[left+"_bp"]-out[right+"_bp"] if sample else None
        out["half_saving_bp"] = float(saving[list(subset)].mean()) if saving is not None else None
        yield out


def ranking(period, active):
    data = [r["rank"] for r in active]
    full = [v for v in data if v["status"]!="INCOMPLETE"]
    used = [v for v in full if v["status"]=="OK"]
    answer: dict = dict(period=period, status="OK" if used else UNKNOWN,
                        ready=len(data), incomplete=len(data)-len(full),
                        complete=len(full), constant=len(full)-len(used), paired=len(used))
    for i, name in enumerate(("H","B","actual")):
        answer[name+"_constant"] = sum(v["constant"][i] for v in full)
        answer[name+"_ties"] = sum(v["ties"][i] for v in full)
        answer[name+"_sd_bp"] = mean([float(v["spread"][i])*BP for v in full])
        if i < 2:
            answer[name+"_rho"] = mean([float(v["rho"][i]) for v in used])
            answer[name+"_positive"] = sum(bool(v["rho"][i] > TOL) for v in used)
    answer["B_minus_H_rho"] = mean([float(v["rho"][1]-v["rho"][0]) for v in used])
    answer["B_higher"] = sum(bool(v["rho"][1]-v["rho"][0] > TOL) for v in used)
    answer["equal"] = sum(bool(abs(v["rho"][1]-v["rho"][0]) <= TOL) for v in used)
    return answer


def direction(value):
    return "B" if value > TOL else "H" if value < -TOL else "tie"


def concordance(period, active):
    """Только счетчики, никакого раскрытия разности доходностей малой группы"""
    result = []
    for weight in WEIGHTS:
        table = []
        for r in active:
            point = r["scores"][weight]
            if point["status"] != "OK":
                continue
            h, b, _ = point["loss"]
            score = direction(float((h-b).mean()))
            growth = direction(r["log_gap"]/BP)
            rank = r["rank"]
            order = direction(float(rank["rho"][1]-rank["rho"][0])) if rank["status"]=="OK" else UNKNOWN
            table.append(dict(LOSS=score, RANK=order, GROWTH=growth))
        for x,y in (("LOSS","RANK"), ("LOSS","GROWTH"), ("RANK","GROWTH")):
            if x == "RANK" and weight != "EQUAL":
                continue
            valid = [item for item in table if UNKNOWN not in (item[x], item[y])]
            counts = {f"{i}_{j}":sum(item[x]==i and item[y]==j for item in valid)
                      for i in ("B","H","tie") for j in ("B","H","tie")}
            result.append(dict(period=period, weight=weight if x=="LOSS" else "UNWEIGHTED",
                               first=x, second=y, ready=len(active), paired=len(valid),
                               unknown=len(active)-len(valid), **counts))
    return result


def capital(period, rows, opening):
    end = rows[-1]["nav"]
    difference = BP*(log(end["B"]/opening["B"])-log(end["H"]/opening["H"]))
    require(isclose(difference, fsum(r["log_gap"] for r in rows), abs_tol=1e-8), "GROWTH")
    return dict(period=period, end=rows[-1]["end"], months=len(rows),
                active=sum(r["n"]>0 for r in rows), H_usd=end["H"], B_usd=end["B"],
                B_minus_H_usd=end["B"]-end["H"], interval_relative_log_bp=difference,
                basis="STRICT" if period=="STRICT" else "FLAT")


def aggregate(rows):
    strict = [r for r in rows if r["end"]<=feed.STRICT_END]
    late = rows[len(strict):]
    tables = {name:[] for name in ("quality","mass","ranks","directions","capital","nodes")}
    for label, part in zip(PERIODS, (strict, late, rows), strict=True):
        active = [r for r in part if r["n"]]
        opening = strict[-1]["nav"] if label=="LATE" else {"H":100000.,"B":100000.}
        tables["capital"].append(capital(label,part,opening))
        tables["ranks"].append(ranking(label,active))
        tables["directions"].extend(concordance(label,active))
        for weight in WEIGHTS:
            tables["mass"].append(mass_table(label,active,weight))
            tables["quality"].extend(quality(label,active,weight))
        for name in BOOKS:
            n = sum(r["n"] for r in active)
            checks = {key:sum(r["checks"][name][key] for r in active)
                      for key in ("crossing_rows","crossing_pairs","below_floor")}
            tables["nodes"].append(dict(period=label, model=name, rows=n, adjacent=n*8,
                                        values=n*9, **checks))
    return tables
