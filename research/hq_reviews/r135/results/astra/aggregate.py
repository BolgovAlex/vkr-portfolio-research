"""Сначала пары внутри месяца, затем равноправные календарные месяцы"""

from math import ceil, fsum

import numpy as np
from r135 import feed
from .api import STEPS
from .metrics import BP, MODELS, CONTROLS, PAIRS, TRIALS

DRAWS = 10000
SEED = 1729


def mean(values):
    return fsum(values) / len(values) if values else None


def valid(values):
    return [v for v in values if v is not None]


def usage(period, active):
    for name in MODELS:
        past = [r["history"] for r in active]
        totals = {k:sum(h[name][k] for h in past)
                  for k in ("root_splits", "depth_two", "second_splits", "mixed_trees")}
        info = {}
        for u in ("rows", "days"):
            sizes = [h[u] for h in past]
            info.update({f"min_{u}":min(sizes, default=None), f"mean_{u}":mean(sizes),
                         f"max_{u}":max(sizes, default=None)})
        yield dict(period=period, model=name, fits=len(active), stages=STEPS*len(active),
                   **totals, **info)


def models(period, active):
    for name in MODELS + CONTROLS:
        scores = [r["metrics"][name] for r in active]
        amounts = [r["moves"][name] for r in active]
        rho = valid([s["rho"] for s in scores])
        edge = valid([s["edge"] for s in scores])
        yield dict(period=period, name=name, forecasts=len(active),
                   incomplete=sum(not r["complete"] for r in active),
                   constant=sum(s["constant"] for s in scores),
                   actual_constant=sum(r["actual_constant"] for r in active),
                   boundary_ties=sum(s["cut"] for s in scores),
                   rho_n=len(rho), rho=mean(rho), quarter_n=len(edge), quarter_bp=mean(edge),
                   moved=sum(int(d > 0) for d in amounts),
                   tiny=sum(int(0 < d <= feed.TOL) for d in amounts),
                   transfer_bp=mean([d*BP for d in amounts]))


def comparison(rows, left, right, metrics, metric, series):
    prefix = "rho" if metric == "rho" else "quarter"
    unit = "" if metric == "rho" else "_bp"
    first, second, delta = [], [], []
    for r in rows:
        a = b = None
        if r["rank_ok"]:
            x, y = r["metrics"][left], r["metrics"][right]
            if x["rho"] is not None and y["rho"] is not None:
                a, b = x[metric], y[metric]
        if a is None or b is None:
            delta.append(None)
            continue
        first.append(a)
        second.append(b)
        delta.append(a - b)
    series[left, right, prefix] = delta
    known = valid(delta)
    n = len(known)
    wins = sum(d > 0 for d in known)
    metrics.update({prefix+"_n":n, prefix+"_left"+unit:mean(first),
                    prefix+"_right"+unit:mean(second), prefix+"_diff"+unit:mean(known),
                    prefix+"_wins":wins, prefix+"_ties":known.count(0),
                    prefix+"_losses":sum(d < 0 for d in known),
                    prefix+"_win_share":wins/n if n else None})


def paired(period, rows, series):
    for left, right in PAIRS:
        record = dict(period=period, left=left, right=right,
                      eligible=sum(int(r["rank_ok"]) for r in rows))
        for key in ("rho", "edge"):
            comparison(rows, left, right, record, key, series)
        yield record


def decisions(period, rows, series):
    for left, right in TRIALS:
        effects = [r["effects"][left,right] if r["rank_ok"] else {} for r in rows]
        distances = [e["distance"] for e in effects if e]
        record = dict(period=period, left=left, right=right, n=len(distances),
                      different=sum(d > 0 for d in distances),
                      above_tolerance=sum(d > BP*feed.TOL for d in distances),
                      distance_bp=mean(distances))
        for key in ("simple", "growth", "lost_mass", "lost_value"):
            values = [e.get(key) for e in effects]
            known = valid(values)
            record[key+"_n"] = len(known)
            record[key+"_bp"] = mean(known)
            if key == "growth":
                record["growth_higher"] = sum(d > 0 for d in known)
                record["growth_equal"] = known.count(0)
            if key in ("lost_mass", "lost_value"):
                next_ok = [v for v, r in zip(values, rows, strict=True)
                           if v is not None and r["next_ready"]]
                record[key+"_next_ready_n"] = len(next_ok)
                record[key+"_next_ready_bp"] = mean(next_ok)
            if key != "simple":
                series[left, right, key] = values
        yield record


def calendar(n, length, draws=DRAWS):
    """Кратности календарных мест в повторах, последний блок при необходимости усечен"""
    starts = np.random.default_rng(SEED).integers(n, size=(draws, ceil(n / length)))
    counts = np.zeros((draws, n), dtype=np.float64)
    index = np.arange(draws)
    for i in range(n):
        pos = (starts[:, i // length] + i % length) % n
        counts[index, pos] += 1
    return counts


def intervals(period, series):
    data = np.array(list(series.values()), dtype=float).T
    present = np.isfinite(data)
    nums = np.where(present, data, 0)
    for length in (6, 3, 12):
        counts = calendar(len(data), length, DRAWS)
        support = counts @ present.astype(float)
        means = np.divide(counts @ nums, support, out=np.full_like(support, np.nan),
                          where=support > 0)
        for k, ((a, b, name), values) in enumerate(series.items()):
            v = means[:,k]
            ok = v[np.isfinite(v)]
            lo, hi = np.quantile(ok, [.025,.975], method="linear") if len(ok) else (None,None)
            yield dict(period=period, left=a, right=b, metric=name,
                       unit="rho" if name == "rho" else "bp", n=len(valid(values)),
                       estimate=mean(valid(values)), block=length, valid_draws=len(ok),
                       lower=lo, upper=hi, status="OK" if len(ok) else "UNKNOWN")


def tables(rows):
    out = {k:[] for k in ("training", "models", "paired", "decisions", "intervals")}
    for period, window in (("STRICT", [r for r in rows if r["end"] <= feed.STRICT_END]),
                           ("LATE", [r for r in rows if r["end"] > feed.STRICT_END]),
                           ("ALL", rows)):
        active = [r for r in window if r["rank_ok"]]
        series = {}
        out["training"].extend(usage(period, active))
        out["models"].extend(models(period, active))
        out["paired"].extend(paired(period, window, series))
        out["decisions"].extend(decisions(period, window, series))
        out["intervals"].extend(intervals(period, series))
    return out
