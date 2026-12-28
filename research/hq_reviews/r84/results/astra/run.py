"""Расчеты R84 Astra. В каждом окне независимый вход, без построения пути"""

import csv
from collections import Counter
from copy import deepcopy
from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import decision as d

BASE = "81b694dcf6d45e695d8aee833869f148d0c20b93"
START_NAV = 100_000_000_000
MICRO = 10**6


def check(ok, error):
    if not ok:
        raise ValueError(error)


def inputs(root):
    pins = d.inventory()
    folder = root/d.R84.relative_to(d.ROOT)
    names = (folder/"astra-paths.txt").read_text().splitlines()
    check(len(names) == len(pins) == 22 and {"/"+p for p in pins} == set(names), "role paths")
    for path in pins:
        d.checked(root, root/path, pins)
    check((HERE/"inputs.sha256").read_bytes().startswith((folder/"astra.sha256").read_bytes()), "role hashes")


def unique(pairs):
    out = dict(pairs)
    check(len(out) == len(pairs), "duplicate key")
    return out


def controls(root, year):
    base = root/d.R84.relative_to(d.ROOT)
    data = json.loads((base/f"shared/control_{year}.json").read_bytes(), object_pairs_hook=unique)
    check(data["label"] == "SYNTHETIC" and data["year"] == year, year)
    with (base.parent/"r82/shared/schedule.csv").open(newline="", encoding="utf-8") as f:
        dates = [w for w in csv.DictReader(f) if w["year"] == year]
    check(len(dates) == 12 and [w["signal"] for w in dates] == sorted(data["signals"]), "windows")
    for row in dates:
        month = data["signals"][row["signal"]]
        check(month["next_session"] == row["next_session"] and "targets" not in month, "slice")
    # Сессии не входят в пробу решения
    return {k: data[k] for k in ("year", "signals", "template")}


def request(data, model, signal, variant="panel") -> dict:
    month = data["signals"][signal]
    ids = month["active"]
    year = data["year"]
    nav = START_NAV
    stock: dict[str, int] = {}
    if signal != d.START[year]:
        outside, = set(month["marks_cents"])-set(ids)
        if variant in ("panel", "more_cash"):
            # Одинаковое правило по порядку, без переноса из предыдущей пробы
            stock = dict(zip(ids[:6], (1000, 1000, 999, 997, 10, 200), strict=True))
            stock[outside] = 101
            if variant == "more_cash":
                nav += 30*MICRO
        elif variant == "cap_hold":
            nav = 65536*10*MICRO
            stock = {ids[d.CAP[model][0]-1]: 6553, outside: 341}
        elif variant in ("exit_333", "exit_334"):
            # На 1 USD выше порога 1000 акций без выхода. Выход стоит 0,003 USD за акцию
            nav = 100013*MICRO
            stock = {outside: 333 if variant == "exit_333" else 334}
        elif variant == "split_cell":
            nav = 100012*100*MICRO
            stock = {outside: 100012}
        elif variant == "split_face":
            stock = {ids[i-1]: 1000 for i in d.CAP[model]}
        else:
            raise ValueError("fixture")
    marks = {code: month["marks_cents"][code] for code in stock}
    cash = nav-sum(q*marks[k]*10000 for k, q in stock.items())
    account = dict(date=signal, model=model, cash_micro=cash, nav_micro=nav, unsettled=[],
                   rights=[], marks_cents=marks, stock=stock)
    return d.kit.decision(year, model, signal, month, data["template"], account)


def validate(req) -> dict:
    original = deepcopy(req)
    ans = d.process(req)
    check(ans["status"] == "OK", ans.get("issues"))
    reply = d.verify(req, json.loads(json.dumps(ans, allow_nan=False, sort_keys=True)))
    check(reply == {"status": "OK"} and req == original, reply)
    return ans


def targets(req, ans, tag):
    book = req["account"]
    for code, result in ans["targets"].items():
        amounts = [Q(p["units"][code]) for p in ans["proof"].values()]
        check(result["shares"] == int(min(amounts)) == int(max(amounts)), code)
        yield dict(**tag, security_id=code, active=int(code in req["active"]),
                   before=book["stock"].get(code, 0), **result, min_units=min(amounts), max_units=max(amounts))


def stats(req, ans, tag):
    """Запасы в б.п. множителя на 1 п.п. зазора в долях исходного капитала"""
    data = d.scenarios.matrices((req["model"], req["date"]), req["forecast"])
    for name, p in ans["proof"].items():
        a, t, denom = (Q(p[key]) for key in ("A", "T", "D"))
        n = req["account"]["nav_micro"]
        cap = [v-1 for v in p["cap"]]
        low = [i for i in range(16) if i not in cap]
        margins = list(map(Q, p["margins"]))
        upper = min(cap, key=margins.__getitem__)
        lower = min(low, key=margins.__getitem__)
        j = min(range(16), key=margins.__getitem__)
        rows = data[name.split("/")[0]]["rows"]
        b = [1+d.U*sum(Q(r[i]) for i in cap) for r in rows]
        # Независимый от текущих позиций запас с худшей оценкой знаменателя
        signed_floor = min(min(Q(r[i]) for r in rows for i in cap),
                           -max(Q(r[i]) for r in rows for i in low))
        uniform = signed_floor-d.F*max(b)/Q(p["slope_floor"])
        check(0 < uniform <= margins[j], "uniform sign")
        # Действителен для всех строк сразу, максимум G и минимум знака могут быть на разных строках
        log_bound = margins[j]/(a*max(b))
        yield dict(**tag, mode=name, A=a, T=t, D=denom, e=p["e"], fee_usd=(1-a)*n/MICRO,
                   min_gross=p["min_gross"], total_slack=p["total_slack"],
                   buys_at_cap=sum(p["z"][i] == 1 for i in cap),
                   sells_at_cap=sum(p["z"][i] == -1 for i in cap),
                   holds_at_cap=sum(p["z"][i] == 0 for i in cap),
                   cap_min_bp_per_pp=100*margins[upper], cap_code=req["active"][upper],
                   cap_row=p["first_rows"][upper], zero_min_bp_per_pp=100*margins[lower],
                   zero_code=req["active"][lower], zero_row=p["first_rows"][lower],
                   min_bp_per_pp=100*margins[j], uniform_bp_per_pp=100*uniform,
                   log_floor_bp_per_pp=100*log_bound, matrix_sha256=p["matrix_sha256"],
                   request_sha256=ans["request_sha256"])


def boundary(tag, name, op, result, want):
    check(result["status"] == want, (name, want, result.get("issues")))
    if want == "OK":
        issue = dict(key="", reason="")
    else:
        check(set(result) == {"status", "issues"} and result["issues"], name)
        issue = result["issues"][0]
    return dict(**tag, test=name, op=op, status=want, key=issue["key"], reason=issue["reason"])


def experiments(data, model, req, ans):
    signal = req["date"]
    tag = dict(year=data["year"], model=model, signal=signal)
    probes = []
    code = req["active"][d.CAP[model][0]-1]
    normal = ans["targets"][code]["shares"]
    more = request(data, model, signal, "more_cash")
    second = validate(more)
    held = request(data, model, signal, "cap_hold")
    hold = validate(held)
    check(hold["targets"][code] == {"shares": 6553, "rule": "HOLD"}, "subgradient")
    check(normal == 999 and second["targets"][code]["shares"] == 1000, "own capital")
    for name, r, accepted in [("same_date", req, ans), ("more_cash", more, second), ("cap_hold", held, hold)]:
        probes.append(boundary(tag, name, "verify", d.verify(r, accepted), "OK"))
    probes.append(boundary(tag, "other_account", "verify", d.verify(more, ans), "STOP"))
    changed = deepcopy(ans)
    changed["request_sha256"] = second["request_sha256"]
    for rec in changed["proof"].values():
        rec["request_sha256"] = second["request_sha256"]
    probes.append(boundary(tag, "other_account_retagged", "verify", d.verify(more, changed), "STOP"))
    changed = deepcopy(ans)
    changed["proof"]["once/binary64"]["margins"][0] = "0"
    probes.append(boundary(tag, "one_margin", "verify", d.verify(req, changed), "STOP"))
    partial = deepcopy(ans)
    del partial["proof"]["separate/exact"]
    probes.append(boundary(tag, "missing_mode", "verify", d.verify(req, partial), "UNKNOWN"))
    probes.append(boundary(tag, "no_proof", "verify", d.verify(req, None), "UNKNOWN"))
    for name, want in (("split_face", "STOP"), ("split_cell", "UNKNOWN")):
        bad = request(data, model, signal, name)
        probes.append(boundary(tag, name, "process", d.process(bad), want))
    edge = []
    for q in (333, 334):
        trial = request(data, model, signal, f"exit_{q}")
        solved = validate(trial)
        expected = Q(100013000-3*q, 100012)
        check(Q(solved["proof"]["separate/exact"]["units"][code]) == expected
              and solved["targets"][code]["shares"] == int(expected), "exit boundary")
        edge.append((f"exit_{q}", trial, solved))
    probes.append(boundary(tag, "same_nav_other_exit", "verify",
                           d.verify(edge[1][1], edge[0][2]), "STOP"))
    witness = dict(**tag, security_id=code, initial_nav_micro=req["account"]["nav_micro"],
                   shares=normal, extra_cash_micro=30*MICRO, other_shares=second["targets"][code]["shares"],
                   hold_nav_micro=held["account"]["nav_micro"], hold_shares=hold["targets"][code]["shares"],
                   hold_A=hold["proof"]["once/exact"]["A"], hold_rule=hold["targets"][code]["rule"],
                   exit_nav_micro=edge[0][1]["account"]["nav_micro"],
                   exit_333_units=edge[0][2]["proof"]["separate/exact"]["units"][code],
                   exit_334_units=edge[1][2]["proof"]["separate/exact"]["units"][code],
                   exit_333_target=edge[0][2]["targets"][code]["shares"],
                   exit_334_target=edge[1][2]["targets"][code]["shares"])
    extra = [("more_cash", more, second), ("cap_hold", held, hold), *edge]
    return probes, witness, [record(variant, r, a) for variant, r, a in extra]


def record(variant, req, ans):
    return dict(variant=variant, year=req["year"], signal=req["signal"], model=req["model"],
                account=req["account"], answer=ans)


def calculate(root):
    inputs(root)
    table, lots, tests, special, proofs = [], [], [], [], []
    for year in d.START:
        data = controls(root, year)
        for model in d.CAP:
            for index, signal in enumerate(sorted(data["signals"])):
                req = request(data, model, signal)
                ans = validate(req)
                tag = dict(year=year, signal=signal, model=model,
                           fixture="mixed" if index else "opening")
                table.extend(stats(req, ans, tag))
                lots.extend(targets(req, ans, tag))
                proofs.append(record(tag["fixture"], req, ans))
                if index == 1:
                    failures, witness, extras = experiments(data, model, req, ans)
                    tests.extend(failures)
                    special.append(witness)
                    proofs.extend(extras)
    check(len(table) == 192 and len(lots) == 812 and len(proofs) == 64, "panel size")
    return dict(signs=table, targets=lots, boundaries=tests, controls=special), proofs


def summary(out) -> dict:
    table = out["signs"]
    floors = {}
    for key in ("cap_min_bp_per_pp", "zero_min_bp_per_pp", "min_bp_per_pp",
                "log_floor_bp_per_pp", "uniform_bp_per_pp"):
        r = min(table, key=lambda x: x[key])
        floors[key] = dict(exact=str(r[key]), display=format(r[key], ".12f"),
                           year=r["year"], model=r["model"], signal=r["signal"], mode=r["mode"])
    opening = table[0]
    uncharged = Q(START_NAV, 10*10*MICRO)
    charged = uncharged*opening["A"]
    return dict(phase="R84", role="astra", label="SYNTHETIC_ONLY", input_commit=BASE,
                input_manifest_sha256=d.INPUTS, years=list(d.START), signals_per_year=12, models=list(d.CAP),
                independent_requests=len(table)//4, representations=len(table), scenario_checks=60*len(table),
                sign_checks=60*16*len(table), unique_optimum=True,
                proof="strict rowwise support and increasing budget on the prescribed face",
                floors=floors, unit="bp per 1 percentage point of total face slack, one interval",
                opening=dict(A=str(opening["A"]), continuous_fee_usd=str(opening["fee_usd"]),
                             charged_units=str(charged), no_fee_units=str(uncharged),
                             target_shares=int(charged), no_fee_shares=int(uncharged),
                             target_value_gap_usd=4*10*(int(uncharged)-int(charged))),
                mixed_cases=sum(r["fixture"] == "mixed" for r in table)//4,
                positions_tested=len(out["targets"]), separate_control_records=16,
                boundary_status=Counter(r["status"] for r in out["boundaries"]),
                optimizer_commands=0, search_imports=0, market_operations=0, market_access="NOT_GRANTED",
                paths_computed=0, realized_return="UNKNOWN", forecast_quality="UNKNOWN",
                joint_acceptance="HQ_PENDING")


def csv_file(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, dest):
    from report import section
    check(not dest.exists() or dest.is_dir() and not any(dest.iterdir()), "nonempty destination")
    out, proofs = calculate(root)
    info = summary(out)
    check(not any(n.startswith("_astra84_r66.") and n.endswith(".search") for n in sys.modules), "search import")
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in out.items():
        csv_file(dest/(name+".csv"), rows)
    (dest/"summary.json").write_text(json.dumps(info, ensure_ascii=False, allow_nan=False, sort_keys=True,
                                                indent=2)+"\n", encoding="utf-8", newline="\n")
    with (dest/"certificates.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for record_ in proofs:
            stream.write(json.dumps(record_, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                    separators=(",", ":"))+"\n")
    (dest/"section.md").write_text(section(out, info).strip()+"\n", encoding="utf-8", newline="\n")
    lines = [sha256(p.read_bytes()).hexdigest()+"  "+p.name+"\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, ImportError) as err:
        raise SystemExit(f"STOP {err}") from err
