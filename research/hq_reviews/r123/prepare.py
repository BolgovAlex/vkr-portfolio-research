"""Подготовить открытые адресные входы по журналу R122"""

import csv
import importlib.util
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HQ = ROOT.parent
OLD = HQ / "r122"
S04 = HQ.parent / "data_foundation/s04"
CONTROL = {("137", "2019-02-13"), ("3", "2021-04-08")}
CLOSED = ("3", "2020-10-08")
ROLES = {"274": "sol_1", "137": "sol_1", "107": "sol_4", "319": "sol_3", "3": "sol_3"}


def require(ok, where):
    if not ok:
        raise ValueError(f"STOP {where}")


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def get(row, fields):
    return {f: row[f] for f in fields.split()}


def emit(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def ident(r):
    return r["issue"], r["date"]


def bridge(src, view, orders):
    ids, reverse = {}, {}
    for r, v, o in zip(src, view, orders, strict=True):
        i, sec = v["issue"], r["security_id"]
        require(
            ids.setdefault(i, sec) == sec and reverse.setdefault(sec, i) == i,
            "соответствие номера",
        )
        require(all(r[k] == v[k] for k in v if k != "issue"), "R117")
        require(
            get(o, "year model date ordinal issue")
            == get(v, "year model date ordinal issue")
            and (o["qty"], o["limit"]) == (r["field_2"], r["field_3"]),
            "R122",
        )
    return ids


def candidates():
    ids = bridge(
        read(HQ / "r70/archive/orders.csv"),
        read(HQ / "r117/shared/r70_orders.csv"),
        read(OLD / "shared/orders.csv"),
    )
    missing = read(OLD / "acceptance/output/missing.csv")
    wanted = {ident(r) for r in missing}
    require(len(missing) == 22 and len(wanted) == 10 and CLOSED in wanted, "пропуски")
    wanted.remove(CLOSED)
    keys = {(ids[i], d): i for i, d in wanted | CONTROL}

    def mapped(name):
        out = {}
        for r in read(HQ / "r87/shared" / (name + ".csv")):
            k = r["security_id"], r["date"]
            if k in keys:
                require(k not in out, name)
                out[k] = r
        require(out.keys() == keys.keys(), name)
        return out

    e, l = mapped("events"), mapped("links")
    old = {
        ident(r): r
        for r in read(OLD / "shared/actions.csv")
        if ident(r) in wanted | CONTROL
    }
    require(
        not any(
            (r["security_id"], r["date"]) in keys
            for r in read(S04 / "event_day_review.csv")
        ),
        "дополнительные записи S04",
    )
    cases = []
    for k, i in sorted(keys.items(), key=lambda z: z[0][1]):
        d = k[1]
        a, b = e[k], l[k]
        require(
            get(a, "year signal date symbol") == get(b, "year signal date symbol")
            and b["status"] == "SIGNAL_ONLY"
            and a["currency"] == "USD",
            "R87",
        )
        require(not a["primary_pay"] and not a["primary_amount"], "архивные условия")
        raw = old[i, d]
        control = (i, d) in CONTROL
        require(
            (raw["rate"] == "UNKNOWN" and raw["due"] == "UNKNOWN") != control,
            "исходные условия",
        )
        cases.append(
            {
                "issue": i,
                "date": d,
                "symbol": a["symbol"],
                "anchor": b["v1_security_id"],
                "signal": a["signal"],
                "pay_hint": a["provider_pay"],
                "assignment": "control" if control else ROLES[i],
                "rate": raw["rate"],
                "due": raw["due"],
            }
        )
    terms = {
        (r["symbol"], r["event_date"]) for r in read(S04 / "primary_event_terms.csv")
    }
    require(
        not any((r["symbol"], r["date"]) in terms for r in cases),
        "есть исходный документ S04",
    )
    return cases


def prepare(dest):
    dest.mkdir(parents=True, exist_ok=False)
    cases = candidates()
    emit(dest, "cases", cases)
    spec = importlib.util.spec_from_file_location(
        "r122", OLD / "acceptance/portfolio.py"
    )
    p = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p)
    actions = {ident(r): r for r in read(OLD / "shared/actions.csv")}
    moves = {
        (r["year"], r["model"], r["date"], r["issue"]): r
        for r in read(OLD / "acceptance/output/movements.csv")
    }
    controls = {p.key(r): r for r in read(OLD / "acceptance/output/daily.csv")}
    claims = []
    for year in ("2019", "2020", "2021"):
        for model in "HBM":
            hist = p.history(p.inputs(year, model, year + "-12-31"))
            for s in hist:
                rec = controls.pop(p.key(s))
                require(s["nav"] == Fraction(rec["nav"]), "остаток")
                for i, q in s["positions"].items():
                    if q != s["prior"].get(i, 0):
                        require(
                            q == int(moves[(*p.key(s), i)]["closing"]), "количество"
                        )
                for i, v in s["claims"].items():
                    r = actions[i, s["date"]]
                    claims.append(
                        {
                            **get(s, "year model date"),
                            "issue": i,
                            "prior": s["prior"][i],
                            "rate": r["rate"],
                            "due": r["due"],
                            "amount": "UNKNOWN" if v is None else str(v),
                            "corrected": r["corrected"],
                        }
                    )
    require(
        not controls and sum(r["amount"] == "UNKNOWN" for r in claims) == 22, "состав"
    )
    emit(dest, "claims", claims)
    emit(dest, "calendar", read(OLD / "shared/calendar.csv"))
    for role in sorted(set(ROLES.values())):
        jobs = [r for r in cases if r["assignment"] == role]
        target = {ident(r) for r in jobs}
        require(len(jobs) == 3 and CLOSED not in target, role)
        emit(dest, role, jobs)
        emit(
            dest,
            role + "_positions",
            [
                get(r, "year model date issue prior")
                for r in claims
                if ident(r) in target
            ],
        )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
