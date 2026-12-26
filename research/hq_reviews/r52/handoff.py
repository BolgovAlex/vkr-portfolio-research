"""Опись общих записей и девяти линейных оценок без перебора раскрытий."""
import csv
import hashlib
from fractions import Fraction
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"
SOURCES = {
    "r33/results/terra_b/output/rights.csv": "64506bd0e9a308ca471213765ad7f2025968bfc06287eec54813cfe5372340fb",
    "r51/inputs/positions.csv": "1817f24c0c9fa89d828f54aebc80c33e3354bf9b446f0f51d11d0cf1122aca18",
    "r52/inputs/allocations.csv": "d8f7788a23288c296cee7cf96e2f57ab3ec212b871456636544fa0058995bb16",
}


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def write(folder, name, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as out:
        w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def run(folder):
    kit, inputs = [], {}
    for file, digest in SOURCES.items():
        path = HQ / file
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == digest, file)
        inputs[path.stem] = list(csv.DictReader(data.decode().splitlines()))
        kit.append(dict(path=path.relative_to(HQ.parents[1]).as_posix(), sha256=digest))
    common = {}
    weights = {}
    for m in "HBM":
        keys, holdings = {}, {}
        for r in inputs["positions"]:
            if r["model"] != m:
                continue
            sid = r["security_id"]
            p, v = int(r["close_0203_cents"]), int(r["close_0228_cents"])
            require(sid not in holdings and r["scope"] == SCOPE, m, sid)
            holdings[sid] = r
            name = "P:" + sid
            keys[name] = dict(key=name, security_id=sid, symbol=r["symbol"], date="2020-02-28",
                              unit="cents", anchor=p, value=v, low=(4*p+4)//5, high=6*p//5,
                              scope=SCOPE)
        require(len(holdings) == 22, m)
        for r in inputs["rights"]:
            if r["model"] != m or r["entry"] != "NEW_IN_WINDOW":
                continue
            sid, day = r["security_id"], r["origin"]
            name = "D:" + sid + ":" + day
            value = Fraction(r["per_share_usd"]) * 1000000
            require(name not in keys and "2020-02-03" < day <= "2020-02-28" and
                    value.denominator == 1 and holdings[sid]["symbol"] == r["symbol"], name)
            keys[name] = dict(key=name, security_id=sid, symbol=r["symbol"], date=day,
                              unit="micro", anchor="", value=int(value), low=0, high=int(value),
                              scope=SCOPE)
        require(len(keys) == 29 and (not common or common == keys), m, "common")
        common = keys
        for variant in ("OLD", "EXIT", "FULL"):
            terms = {}
            for name in sorted(keys):
                r = holdings[keys[name]["security_id"]]
                traded = variant == "FULL" or variant == "EXIT" and r["active"] == "0"
                n = int(r["after"] if traded else r["before"])
                terms[name] = n * (10000 if name.startswith("P:") else 1)
            weights[m, variant] = terms
    levels = []
    for r in inputs["allocations"]:
        m, v = r["model"], r["variant"]
        coeff = weights.pop((m, v))
        start = sum(t * common[k]["anchor"] for k, t in coeff.items() if k.startswith("P:"))
        offset = int(r["before_micro"]) - int(r["fee_micro"]) - start
        end = offset + sum(t * common[k]["value"] for k, t in coeff.items())
        require(start == int(r["equity_micro"]) and end == int(r["end_micro"]), m, v)
        levels.append(dict(model=m, variant=v, constant_micro=offset, known_micro=end,
                           scope=SCOPE, **coeff))
    require(not weights, "missing variants")
    folder.mkdir()
    write(folder, "kit.csv", kit)
    write(folder, "keys.csv", [common[k] for k in sorted(common)])
    write(folder, "forms.csv", levels)
    ok = all(k["low"] <= k["value"] <= k["high"] for k in common.values())
    print("MATCH 22 prices, 7 new rights, 9 fixed portfolios, BAND20", "OK" if ok else "INCOMPATIBLE")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
