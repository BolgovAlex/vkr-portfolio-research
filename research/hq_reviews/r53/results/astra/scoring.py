"""Квантильная потеря и CRPS при фиксированных исходах и позициях"""

from fractions import Fraction as F

from source import BOOKS, CASES, FORECASTS, METHODS, SIZE, V, check

LEVELS = ("0.05", "0.50", "0.95")
METRICS = ("quantile", "crps_once", "crps_separate")


def sign(x):
    return int(x > 0) - int(x < 0)


def mean(xs):
    return F(sum(xs), len(xs))


def weighted(xs, weights):
    return sum(x*w for x, w in zip(xs, weights, strict=True))


def pinball(y, q, a):
    return (a-int(y < q))*(y-q)


def coverage(y, nodes):
    lo, _, hi = nodes
    return "BELOW" if y < lo else "ABOVE" if y > hi else "INSIDE"


def security(sample, i):
    return dict(security_id=sample.ids[i], symbol=sample.symbols[i], index0=i)


def quantiles(sample):
    scores, coverage_rows, levels = [], [], []
    losses = {}
    per_node = {}
    for forecast in FORECASTS:
        for i, nodes in enumerate(sample.nodes[forecast]):
            y = sample.observed["y"][i]
            error = y-nodes[1]
            for label, q in zip(LEVELS, nodes, strict=True):
                value = pinball(y, q, F(label))
                scores.append(dict(**security(sample, i), forecast=forecast, level=label,
                                   loss=value, quantile=q, y=y))
                per_node[forecast, label, i] = value
            coverage_rows.append(dict(**security(sample, i), forecast=forecast,
                                      median_error=error, median_sign=sign(error),
                                      position=coverage(y, nodes), width=nodes[2]-nodes[0],
                                      loss=mean([per_node[forecast, a, i] for a in LEVELS])))
        for case, outcomes in sample.observed.items():
            losses["quantile", forecast, case] = tuple(
                mean([pinball(y, q, F(a)) for a, q in zip(LEVELS, nodes, strict=True)])
                for y, nodes in zip(outcomes, sample.nodes[forecast], strict=True))
    for model, book in sample.books.items():
        w = book.weights()
        for level in LEVELS:
            h, b = [weighted([per_node[f, level, i] for i in range(SIZE)], w) for f in FORECASTS]
            levels.append(dict(model=model, level=level, hist=h, ml=b, gap=b-h))
    return dict(scores=scores, coverage=coverage_rows, levels=levels), losses


def distribution(xs, observed):
    ordered = sorted(xs)
    n = len(ordered)
    spread = F(sum((2*j+1-n)*x for j, x in enumerate(ordered)), n*n)
    distances = {k: mean([abs(x-y) for x in xs]) for k, y in observed.items()}
    y = observed["y"]
    return dict(y=y, mean_abs=distances["y"], half_pair=spread, crps=distances["y"]-spread,
                crps_p=distances["p"]-spread, crps_jan=distances["jan"]-spread,
                below=sum(x < y for x in xs), equal=sum(x == y for x in xs),
                above=sum(x > y for x in xs))


def distributions(sample):
    rows, accounts, losses = [], [], {}
    for method in METHODS:
        projected = {}
        for forecast in FORECASTS:
            matrix = sample.matrices[method, forecast]
            securities = []
            for i, column in enumerate(zip(*matrix, strict=True)):
                observed = {k: t[i] for k, t in sample.observed.items()}
                record = distribution(column, observed)
                rows.append(dict(method=method, forecast=forecast, model="",
                                 **security(sample, i), **record))
                securities.append(record)
            for case, key in zip(CASES, ("crps", "crps_p", "crps_jan"), strict=True):
                losses["crps_"+method, forecast, case] = tuple(r[key] for r in securities)
            for model, book in sample.books.items():
                rates = [book.rate(row) for row in matrix]
                observed = {k: book.rate(t) for k, t in sample.observed.items()}
                record = distribution(rates, observed)
                rows.append(dict(method=method, forecast=forecast, model=model, security_id="",
                                 symbol="", index0="", **record))
                projected[forecast, model] = record
        for model, book in sample.books.items():
            h, b = (projected[f, model] for f in FORECASTS)
            gap = b["crps"]-h["crps"]
            interim = b["crps_jan"]-h["crps_jan"]
            last = h["y"] - book.rate(sample.observed["jan"])
            accounts.append(dict(method=method, model=model, equity_micro=sum(book.amounts),
                                 fee_micro=sum(book.fees), result_micro=V*h["y"], last_micro=V*last,
                                 rate=h["y"], hist=h["crps"], ml=b["crps"], gap=gap,
                                 mean_abs_gap=b["mean_abs"]-h["mean_abs"],
                                 half_pair_gap=b["half_pair"]-h["half_pair"],
                                 gap_p=b["crps_p"]-h["crps_p"], gap_jan=interim,
                                 gap_last_change=gap-interim))
    return dict(crps=rows, portfolio=accounts), losses


def gaps(losses, metric, case="y"):
    h, b = [losses[metric, f, case] for f in FORECASTS]
    return tuple(y-x for x, y in zip(h, b, strict=True))


def ranking(sample, losses):
    for metric in METRICS:
        h, b = [losses[metric, f, "y"] for f in FORECASTS]
        d = gaps(losses, metric)
        interim = gaps(losses, metric, "jan")
        for i, gap in enumerate(d):
            yield dict(metric=metric, **security(sample, i), hist=h[i], ml=b[i], gap=gap,
                       winner="ML" if gap < 0 else "HIST" if gap > 0 else "TIE",
                       contribution=gap/SIZE, last_change=(gap-interim[i])/SIZE,
                       hist_rank=sorted(h).index(h[i])+1,
                       ml_rank=sorted(b).index(b[i])+1, gap_rank=sorted(d).index(gap)+1)


def comparison(sample, losses, crps_rows):
    means, details, groups = [], [], []
    deltas = {key: gaps(losses, key) for key in METRICS}
    for model in BOOKS:
        book = sample.books[model]
        w = book.weights()
        totals = {k: weighted(d, w) for k, d in deltas.items()}
        for metric, d in deltas.items():
            h, b = [weighted(losses[metric, f, "y"], w) for f in FORECASTS]
            total = totals[metric]
            before = weighted(gaps(losses, metric, "jan"), w)
            check(total == b-h, (model, metric))
            terms = {}
            for name in ("mean_abs", "half_pair"):
                terms[name+"_gap"] = None
                if metric != "quantile":
                    x, y = [weighted([r[name] for r in crps_rows if r["forecast"] == f
                                      and not r["model"] and "crps_"+r["method"] == metric], w)
                            for f in FORECASTS]
                    terms[name+"_gap"] = y-x
            means.append(dict(metric=metric, model=model, max_weight=max(w), hist=h, ml=b, gap=total,
                              gap_p=weighted(gaps(losses, metric, "p"), w),
                              gap_jan=before, gap_last_change=total-before, **terms))
            for code, winner in ((-1, "ML"), (1, "HIST"), (0, "TIE")):
                used = [i for i, x in enumerate(d) if sign(x) == code and w[i]]
                net = sum((book.amounts[i]*sample.observed["y"][i]-book.fees[i] for i in used), F(0))
                groups.append(dict(model=model, metric=metric, winner=winner, positions=len(used),
                                   symbols=" ".join(sample.symbols[i] for i in used),
                                   result_micro=net, contribution=sum((d[i]*w[i] for i in used), F(0))))
        for i, weight in enumerate(w):
            e, fee = book.amounts[i], book.fees[i]
            y, p, jan = [sample.observed[c][i] for c in CASES]
            fields = {}
            for metric, d in deltas.items():
                contribution = d[i]*weight
                fields[metric+"_contribution"] = contribution
                fields[metric+"_without"] = (totals[metric]-contribution)/(1-weight)
            details.append(dict(model=model, **security(sample, i), weight=weight, invested_micro=e,
                                fee_micro=fee, y=y, p=p, jan=jan, result_micro=e*y-fee,
                                last_micro=e*(y-jan), **fields))
    return dict(weighted=means, contributions=details, groups=groups,
                ranking=list(ranking(sample, losses))), deltas
