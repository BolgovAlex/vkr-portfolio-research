"""Reproduce the two HQ anchors before the 201 x 4 x 2 rows and 44 x 4 holds."""
import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
M4 = ROOT / "S09_M4"
HQ = ROOT / "research/hq_reviews/r18"
sys.path.insert(0, str(HERE))
from bounds import Case, Matrix, F, SCALE, fixed, floor, envelope, require

FOCUS = {("H", "2019-12-31", "FE"): "PAIR:ED", ("H", "2020-04-30", "CHRW"): "PAIR:WMT"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def table(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


def js(data):
    return (json.dumps(data, ensure_ascii=False, indent=2)+"\n").encode()


def load():
    pins = json.loads((HERE/"inputs.json").read_bytes())["files"]
    m4 = json.loads((M4/"outputs.json").read_bytes())
    for name, sha in pins.items():
        require(digest((ROOT/name).read_bytes()) == sha, name)
        if name.startswith("S09_M4/") and name[7:] in m4:
            require(m4[name[7:]] == sha, "M4 pin")
    subprocess.run([sys.executable, "-I", "-S", "-B", str(HQ/"kelly.py")], check=True)
    controls = table(HQ/"kelly.csv")
    require(len(controls) == 8 and all(int(r["archive_feasible"]) == (r["ticker"] == "FE")
            for r in controls), "anchor archive")
    lots = table(M4/"lots.csv")
    index = {(r["model"], r["signal"], r["security_id"]): r for r in lots}
    require(len(index) == len(lots) == 440, "keys")
    models = {}
    queue = []
    for path in sorted((M4/"certificates").glob("*.json")):
        require("S09_M4/certificates/"+path.name in pins, "unexpected file")
        data = json.loads(path.read_bytes())
        s = data["state"]
        key = s["model"], s["day"]
        require(key not in models and s["model"] in ("H", "B") and
                "2019-12-31" <= s["day"] <= "2020-11-30" and
                max(s["last_rank_exit"], s["last_train_exit"]) < s["day"], "period")
        require(path.stem == "_".join(key), "state key")
        matrices = {r: Matrix(data["matrices"][r]) for r in ("separate", "once")}
        cases = {(c["rounding"], c["current"]): c for c in data["cases"]}
        require(len(cases) == len(data["cases"]) == 4, "four systems")
        models[key] = [Case(s, cases[r, m], matrices[r]) for r in ("separate", "once")
                       for m in ("exact", "binary64")]
        for i, k in enumerate(s["ids"]):
            lot = index[key+(k,)]
            pos = s["positions"][k]
            require(F(lot["price"]) == F(pos["price"]) and int(lot["held"]) == pos["held"]
                    and lot["ticker"] == s["tickers"][i], "join")
            if lot["classification"] in ("BUY", "SELL", "HOLD"):
                item = key+(lot["ticker"],)
                rank = list(FOCUS).index(item) if item in FOCUS else 2
                queue.append(((rank, key[1], key[0] == "B", i), key, i, lot, FOCUS.get(item)))
    require(len(models) == 24 and len({k[1] for k in models}) == 12, "calendar")
    require(Counter(z[3]["classification"] for z in queue) ==
            {"BUY": 185, "SELL": 16, "HOLD": 44}, "queue")
    return models, sorted(queue)


def line(obj, lot, i, side, rid, focus, attempts, vectors):
    c = obj.case
    k = lot["security_id"]
    hold = lot["classification"] == "HOLD"
    m = int(lot["quantity"])
    step = obj.step[i]
    lo, hi = obj.box[i]
    require(c["face"][i] == lot["face"], "face")
    if hold:
        require(m == int(lot["held"]) > 0 and lo <= obj.c[i] <= hi and
                c["face"][i] == "hold", "kink")
        lo = hi = obj.c[i]
        margin = F(c["margin"][k])
        require(margin > 0, "positive derivative margin")
        side = "down" if lo >= m*step else "up"
        b = m*step
        require(m-1 <= lo/step < m+1, "adjacent hold")
    else:
        require(m*step < lo <= hi < (m+1)*step, "interior cell")
        b = (m+int(side == "up"))*step
        margin = F(0)
    distance = lo-b if side == "down" else b-hi
    require(distance >= 0, "distance")
    slack, cost = envelope(obj.c, obj.exits, i, b)
    result = dict(row_id=rid, model=c["model"], signal=c["day"], security_id=k,
                  ticker=lot["ticker"], rounding=c["rounding"], current=c["current"],
                  classification=lot["classification"], side=side, quantity=m,
                  threshold=str(b), distance=str(distance), lower="", upper="",
                  status="IMPOSSIBLE", attained="NA", direction="", price=lot["price"],
                  nav=str(obj.nav), face=lot["face"], turnover_at_10b=str(cost),
                  feasibility_slack=str(slack), pair_upper="")
    if (side == "down" and b == 0) or (side == "up" and slack < 0):
        require(not hold, "unreachable hold threshold")
        return result
    if distance == 0:
        require(hold and side == "down", "unexpected equality")
        result.update(status="ZERO", attained="NO", lower="0", upper="0", direction="TO_ZERO")
    else:
        curvature = distance**2/(2*obj.mx.top**2*obj.mx.diag[i])
        lower = floor(SCALE*(curvature+margin*distance))
        (upper, vec), tried, pair = obj.test(i, b, focus)
        require(0 < lower <= upper, "bound order "+rid)
        result.update(status="BOUNDED", attained="YES" if side == "up" else "NO",
                      lower=fixed(lower), upper=fixed(upper), direction=vec["direction"])
        vectors[rid] = vec
        attempts[rid] = tried
        if pair:
            vectors[rid+"_pair"] = pair
            result["pair_upper"] = pair["upper"]
    if hold:
        result.update(margin=str(margin), signed_offset=str(lo-b), mechanical=floor(lo/step),
                      cash_status="ALREADY" if side == "up" else result["status"],
                      cash_attained="YES" if side == "up" else "NO",
                      cash_lower="0" if side == "up" else result["lower"],
                      cash_upper="0" if side == "up" else result["upper"])
    return result


def group(rows):
    ok = [r for r in rows if r["status"] == "BOUNDED"]
    out = dict(rows=len(rows), status=dict(sorted(Counter(r["status"] for r in rows).items())))
    if ok:
        for field in ("lower", "upper"):
            best = min(ok, key=lambda x: F(x[field]))
            out["minimum_"+field] = best[field]
            out["argmin_"+field] = [x["row_id"] for x in ok if x[field] == best[field]]
    return out


def calculation():
    models, queue = load()
    vectors, attempts = defaultdict(dict), defaultdict(dict)
    trades, holds, systems, journal = [], [], [], []
    journal.append(dict(event="HQ", file="research/hq_reviews/r18/kelly.csv",
                        rows=8, sha256=digest((HQ/"kelly.csv").read_bytes())))
    for _, key, i, lot, focus in queue:
        hold = lot["classification"] == "HOLD"
        rows = holds if hold else trades
        tag = "_".join(key)
        for obj in models[key]:
            for side in ([None] if hold else ["down", "up"]):
                rid = ("H" if hold else "T")+f"{len(rows)+1:04d}"
                row = line(obj, lot, i, side, rid, focus, attempts[tag], vectors[tag])
                rows.append(row)
        part = rows[-4 if hold else -8:]
        journal.append(dict(event="HOLD" if hold else "TRADE", state=tag, ticker=lot["ticker"],
                            first=part[0]["row_id"], last=part[-1]["row_id"],
                            counts=dict(Counter(r["status"] for r in part))))
    require(len(trades) == 1608 and len(holds) == 176, "coverage")
    out = {"trades.csv": csv_bytes(trades), "holds.csv": csv_bytes(holds),
           "anchors.csv": csv_bytes(trades[:16])}
    for key in sorted(models):
        tag = "_".join(key)
        for o in models[key]:
            c = o.case
            systems.append(dict(model=key[0], signal=key[1], rounding=c["rounding"],
                                current=c["current"], matrix=o.mx.sha, exits=str(o.exits),
                                dependent=c["dependent_total"], g_floor=str(o.gmin),
                                g_ceiling=str(o.mx.top), dimension=len(o.mx.diag),
                                **{"inv_"+str(j): fixed(-floor(-v*SCALE))
                                   for j, v in enumerate(o.mx.diag)}))
        out["vectors/"+tag+".json"] = js(vectors[tag])
        out["trials/"+tag+".json"] = js(attempts[tag])
    out["systems.csv"] = csv_bytes(systems)
    statuses = Counter("INFEASIBLE" if v == "INFEASIBLE" else "PASS"
                       for t in attempts.values() for a in t.values() for v in a.values())
    summary = dict(trades=group(trades), holds=group(holds), directions=dict(statuses),
                   hold_cash=dict(Counter(r["cash_status"] for r in holds)),
                   by_model={m: group([r for r in trades if r["model"] == m]) for m in "HB"},
                   by_side={s: group([r for r in trades if r["side"] == s]) for s in ("down", "up")},
                   by_class={s: group([r for r in trades if r["classification"] == s])
                             for s in ("BUY", "SELL")}, calls=dict(optimizer=0, engine=0))
    out["summary.json"] = js(summary)
    journal.append(dict(event="END", systems=len(systems), trades=len(trades), holds=len(holds),
                        attempts=sum(statuses.values()), reason="fixed_queue_complete"))
    out["journal.jsonl"] = "".join(json.dumps(r)+"\n" for r in journal).encode()
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="materialize M5 tables")
    args = parser.parse_args()
    outputs = calculation()
    outputs["outputs.json"] = js({k: digest(v) for k, v in sorted(outputs.items())})
    for name, raw in outputs.items():
        path = HERE/name
        if args.write:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(raw)
        require(path.read_bytes() == raw, name)
    print("S09-M5", len(outputs), "files verified", digest(outputs["outputs.json"]))
