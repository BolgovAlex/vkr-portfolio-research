"""Дневные разности на общих назначениях в исходных ценах"""

from itertools import product

from source import METRICS, MODELS, PAIRS, usd


def assignments(events):
    codes = ["".join(s) for s in product(*("KDO" if e.due else "KO" for e in events))]
    return sorted(codes, key=lambda s: (-s.count("K"), s))


def balances(archive, date, code):
    result = {}
    for m in MODELS:
        nav, rights, cash = archive.daily[date, m]
        for event, action in zip(archive.events, code, strict=True):
            if event.ex > date or action == "K":
                continue
            amount = event.amounts[m]
            paid = event.due and event.due <= date
            if action == "O":
                nav -= amount
                if paid:
                    cash -= amount
                else:
                    rights -= amount
            elif paid:
                cash -= amount
                rights += amount
        result[m] = nav, rights, cash
    return result


def order(values):
    return ">".join("=".join(m for m in MODELS if values[m] == v)
                    for v in sorted(set(values.values()), reverse=True))


def contrast(samples, pair):
    i, j = pair.split("-")
    d = {s: row[i] - row[j] for s, row in samples.items()}
    base = d["KKKKK"]
    low, high = min(d, key=d.__getitem__), max(d, key=d.__getitem__)
    signs = {}
    for s, v in d.items():
        signs.setdefault((v > 0) - (v < 0), s)
    if len(signs) == 1:
        status = "STABLE"
    elif base == 0:
        status = "TIE_BROKEN"
    elif (-1 if base > 0 else 1) in signs:
        status = "REVERSAL"
    else:
        status = "TIE_REACHED"
    return dict(pair=pair, base_usd=usd(base), min_usd=usd(d[low]), max_usd=usd(d[high]),
                min_code=low, max_code=high, negative=signs.get(-1, ""), zero=signs.get(0, ""),
                positive=signs.get(1, ""), status=status)


def daily_tables(archive, codes):
    ranges, ranks = [], []
    for date in archive.days:
        cases = {s: balances(archive, date, s) for s in codes}
        for n, metric in enumerate(METRICS):
            for k in range(6):
                samples = {s: {m: b[m][n] for m in MODELS}
                           for s, b in cases.items() if 5 - s.count("K") <= k}
                key = dict(date=date, metric=metric, budget=k)
                for pair in PAIRS:
                    ranges.append(dict(**key, **contrast(samples, pair)))
                reached = {}
                for s, values in samples.items():
                    reached.setdefault(order(values), s)
                for ranking, witness in reached.items():
                    ranks.append(dict(**key, ranking=ranking, code=witness,
                                      changes=5 - witness.count("K")))
    return dict(sensitivity=ranges, orders=ranks)
