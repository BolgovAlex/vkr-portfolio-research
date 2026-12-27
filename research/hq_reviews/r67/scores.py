"""Сопоставление прогнозных ошибок на одной сетке и одном составе активов"""
import csv
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
OBS = HQ / "r66/observations"
SOURCE = HQ / "r25/results/astra"
METHODS = ("history", "boosted_market")
LEVELS = (5, 50, 95)
COLUMNS = ("h_distance", "b_distance", "h_spread", "b_spread", "h_loss", "b_loss", "delta")
QUANTILES = "three_quantiles"
MARGINAL = "marginal_crps"
BASKET = "basket_crps"


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def require(ok, key):
    if not ok:
        raise ValueError(key)


def index(rows, *columns):
    result = {}
    for r in rows:
        key = tuple(r[c] for c in columns)
        require(key not in result, key)
        result[key] = r
    return result


def display(value):
    if isinstance(value, F):
        return format(Decimal(value.numerator) / Decimal(value.denominator), ".12f")
    return value


def write(folder, name, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as stream:
        table = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        table.writeheader()
        for row in rows:
            table.writerow({k:display(v) for k,v in row.items()})


def mean(values):
    seq = list(values)
    return sum(seq, F(0)) / len(seq)


def levels(y, q):
    return tuple((y - value) * (level - 100 * (y < value)) * 100
                 for value,level in zip(q, LEVELS, strict=True))


def loss(y, q):
    return mean(levels(y, q))


def loss_gap(y, h, b):
    return loss(y,b) - loss(y,h)


def crps(y, values):
    # Полусумма расстояний равна сумме разностей всех неупорядоченных пар
    n = len(values)
    spread = sum((2*i+1-n) * x for i,x in enumerate(sorted(values))) * 10000 / (n*n)
    distance = mean(abs(y - x) for x in values) * 10000
    return distance, spread, distance - spread


def components(y, h, b):
    hd,hs,hl = crps(y,h)
    bd,bs,bl = crps(y,b)
    return hd,bd,hs,bs,hl,bl,bl-hl


def matrix(date, method, ids):
    path = SOURCE / "matrices" / f"{date}_{method}_separate.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        raw = csv.reader(stream)
        require(next(raw) == ids, path)
        rows = [list(map(F,row)) for row in raw]
    require(len(rows) == 60 and all(len(r) == 16 and min(r) >= -1 for r in rows), path)
    return rows


def sample():
    forecasts = index(read(SOURCE / "forecasts.csv"), "signal","security_id","method")
    ordered = read(OBS / "panel.csv")
    require(len(index(ordered, "signal","security_id")) == 192 and len(forecasts) == 384, "coverage")
    days = defaultdict(list)
    for r in ordered:
        date, sid = r["signal"], r["security_id"]
        qs = []
        for m in METHODS:
            forecast = forecasts[date,sid,m]
            q = tuple(F(forecast[f"q{lev:02d}"]) for lev in LEVELS)
            require(q == tuple(sorted(q)) and forecast["last_train_exit"] < date
                    and forecast["ordinal"] == r["ordinal"], (date,sid,m))
            qs.append(q)
        y = None
        if r["status"] == "CONDITIONAL":
            y = (F(r["exit_usd"]) + F(r["known_rights_usd"])) / F(r["entry_usd"]) - 1
        days[date].append((r, y, *qs))
    require(len(days) == 12, "signals")
    for date, data in days.items():
        ids = [row["security_id"] for row,*_ in data]
        require([int(row["ordinal"]) for row,*_ in data] == list(range(1,17)), date)
        yield date,data,[matrix(date,m,ids) for m in METHODS]


def report(date, measure, cols):
    return dict(signal=date,measure=measure,**{k+"_bp":v for k,v in zip(COLUMNS,cols,strict=True)})


def matched(folder):
    by_asset, by_month, total = [], [], []
    for date, data, (hm,bm) in sample():
        if any(y is None for _,y,*_ in data):
            continue
        scores, base = [], []
        for i,(r,y,h,b) in enumerate(data):
            hcol = [s[i] for s in hm]
            bcol = [s[i] for s in bm]
            parts = components(y, hcol, bcol)
            scores.append(parts)
            base.append((loss(y,h), loss(y,b)))
            by_asset.append(dict(security_id=r["security_id"],y=y,**report(date,MARGINAL,parts)))
        hl,bl = map(mean, zip(*base))
        by_month.append(report(date,QUANTILES,["NA"]*4 + [hl,bl,bl-hl]))
        by_month.append(report(date,MARGINAL,list(map(mean,zip(*scores)))))
        z = sum(y for _,y,*_ in data) / 20
        # До проекции сохраняем совместные строки, одинаковая доля каждого актива 1/20
        basket = components(z,[sum(r)/20 for r in hm],[sum(r)/20 for r in bm])
        by_month.append(report(date,BASKET,basket))
    require(len(by_month) == 27 and len(by_asset) == 144, "complete baskets")
    for measure in (QUANTILES,MARGINAL,BASKET):
        rows = [r for r in by_month if r["measure"] == measure]
        fields = {}
        for k in COLUMNS:
            key = k + "_bp"
            fields[key] = mean(r[key] for r in rows) if rows[0][key] != "NA" else "NA"
        diff = [r["delta_bp"] for r in rows]
        omitted = [mean(diff[:i] + diff[i+1:]) for i in range(len(diff))]
        total.append(dict(measure=measure,dates=len(diff),b_better=sum(d<0 for d in diff),
                          equal=diff.count(0),h_better=sum(d>0 for d in diff),**fields,
                          omit_min_bp=min(omitted),omit_max_bp=max(omitted)))
    folder.mkdir()
    write(folder,"marginal.csv",by_asset)
    write(folder,"matched.csv",by_month)
    write(folder,"summary.csv",total)
    return by_month


if __name__ == "__main__":
    matched(Path(sys.argv[1]))
