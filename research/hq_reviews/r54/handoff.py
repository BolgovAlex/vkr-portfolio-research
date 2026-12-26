"""Опись состояния и искусственных редакций одной сессии без расчета результата."""
import csv
import hashlib
from fractions import Fraction
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "SYNTHETIC_ONLY"
SOURCES = {
    "r44/inputs/cash.csv": "8baaa59fa742ea268b311b6fbf67b744a4e0aa3cd92bf06963116b852af5d6bf",
    "r44/inputs/conditions.csv": "8f7b1df9e81da901c39c6420c8301a910289e4b499eac3d07087ded26b355922",
    "r45/results/sol_1/output/packets.csv": "13f6be0fbba9534f17003aca4092e44017c08764b57ebe91e516847ec23f9f0f",
    "r45/results/sol_3/output/rights.csv": "bb2bacc5788ecaabcf86daf5b2569f467e5acf8d67b4f293318c29490033cbc1",
    "r47/results/sol_4/output/requests.csv": "7f442c1d436cc20cdee7423b83fa09593f8311facc0ea6230c49679b84746dd3"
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

    def money(value):
        amount = Fraction(value) * 10**6
        require(amount.denominator == 1, "money")
        return int(amount)

    universe, packets, old, cash = [], [], [], []
    ids = {x["security_id"]: x for x in inputs["requests"]}
    px = {x["security_id"]: x for x in inputs["conditions"]}
    require(len(ids) == len(inputs["requests"]) == 24 and len(px) == len(inputs["conditions"]) == 19,
            "source")
    require({k for k in ids if ids[k]["need_price"] == "YES"} == px.keys(), "prices")
    for x in inputs["cash"]:
        cash.append(dict(model=x["model"], cash_micro=money(x["cash_usd"]),
                         reserve_micro=money(x["reserve_usd"]), scope=SCOPE))
    for x in inputs["packets"]:
        k, q = x["security_id"], int(x["change"])
        require(k in ids and x["submission"] == "STOP", k)
        if q:
            require(x["limit_cents"] == px[k]["limit_cents"] and
                    px[k]["trade_side"] == ("BUY" if q > 0 else "SELL"), k)
        packets.append(dict(model=x["model"], security_id=k, held=int(x["held"]), change=q,
                            limit_cents=int(x["limit_cents"]) if q else "",
                            required_exit=x["required_exit"], scope=SCOPE))
    for x in inputs["rights"]:
        k = x["security_id"]
        require(k in ids and x["actual_credit"] == x["actual_available"] == "UNKNOWN", k)
        old.append(dict(model=x["model"], security_id=k, origin=x["origin"],
                        amount_micro=money(x["amount_usd"]), non_session=x["blocks_transition"],
                        scope=SCOPE))
    require(len(cash) == 3 and len(packets) == 59 and len(old) == 18, "state")
    rates = {"CUSIP.00206R102": 110000, "CUSIP.233331107": 230000, "CUSIP.478160104": 370000}
    events, versions = [], []
    order = {k: i for i, k in enumerate(sorted(px), 1)}
    for k in sorted(ids):
        row = ids[k]
        require(row["need_events"] == "YES" and row["events_status"] == "UNKNOWN", k)
        universe.append(dict(security_id=k, correction_tick=order.get(k, ""),
                             need_price=row["need_price"], need_events="YES", scope=SCOPE))
        events.append(dict(session="S", security_id=k, event_type="CASH" if k in rates else "NONE",
                           rate_micro=rates.get(k, 0), scope=SCOPE))
        if k in px:
            limit = int(px[k]["limit_cents"])
            correction = limit + (1 if px[k]["trade_side"] == "BUY" else -1)
            for version, tick, amount in ((1, 0, int(px[k]["mark_cents"])), (2, order[k], correction)):
                versions.append(dict(session="S", security_id=k, version=version,
                                     available_tick=tick, cents=amount, scope=SCOPE))
    versions.sort(key=lambda r: (-r["available_tick"], r["security_id"]))
    folder.mkdir()
    for name, rows in (("kit", kit), ("universe", universe), ("packets", packets), ("old", old),
                       ("cash", cash), ("events", events), ("versions", versions)):
        write(folder, name + ".csv", rows)
    def digest(name):
        return hashlib.sha256((folder / (name + ".csv")).read_bytes()).hexdigest()

    write(folder, "certificate.csv", [dict(session="S", data_version="TEST_V1", scope=SCOPE,
                                          universe_sha256=digest("universe"),
                                          events_sha256=digest("events"), records=len(events),
                                          cash_events=len(rates), completeness="FIXTURE_ONLY",
                                          market_completeness="UNKNOWN", authorization="NOT_GRANTED")])


if __name__ == "__main__":
    run(Path(sys.argv[1]))
