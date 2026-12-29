"""R98 Astra. Только статическая поправка к итогам трех годовых стартов"""

import csv
from fractions import Fraction as Q
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra_model as model
import astra_steps as step

BASE = "ee24c14effe6d0ffd8aee71499e158b8cfa88184"
PIN = "518235b3a673a4005546663b5b99f335b6a8ea84324da7c09803c02dcfe9331c"
P = "research/hq_reviews/r98"
YEARS = ("2019", "2020", "2021")


def load(root):
    def checked(name, digest):
        data = (root/name).read_bytes()
        model.require(hashlib.sha256(data).hexdigest() == digest, "SHA-256 "+name)
        return data.decode("utf-8")
    pins = {}
    for line in checked(P+"/astra.sha256", PIN).splitlines():
        digest, name = line.split()
        pins[name] = digest
    records = {}
    for key in ("orders", "packets", "years", "controls", "domain"):
        path = f"{P}/shared/{key}.csv"
        data = checked(path, pins[path])
        records[key] = list(csv.DictReader(io.StringIO(data)))
        model.require({r["year"] for r in records[key]} == set(YEARS), "Годы "+key)
    return records


def first_problem(issues):
    when = min((d for d, key in issues), default=None)
    return when, "|".join(sorted(k for d, k in issues if d == when))


def check_points(data, curve):
    result = []
    for rate in model.CHECKS:
        c = next(c for c in curve if c.hi >= rate)
        issues = []
        for m in model.MODELS:
            issues.extend(data["issues"][m][rate])
            model.require(c.nav[m] == data["nav"][m]-data["costs"][m][rate], "Контроль итогов")
        when, why = first_problem(issues)
        status = "UNKNOWN" if any(k.endswith("UNKNOWN") for _, k in issues) else "PASS"
        if any(not k.endswith("UNKNOWN") for _, k in issues):
            status = "FAIL"
        if data["last"] is not None:
            model.require((status == "PASS") == (rate <= data["last"]), "Область на контроле")
        result.append(dict(year=data["year"], bp=rate, status=status,
                           first_obstacle=when, reasons=why, order=step.order(c.nav),
                           **{k.replace("-", "")+"_micro": c.gap(k) for k in model.PAIRS}))
    return result


def direct(data, rate):
    return {m: data["nav"][m]-model.condition(data["books"][m], rate)[0] for m in model.MODELS}


def solve_year(tables, year) -> dict[str, list[dict]]:
    data = model.prepare({key: [r for r in rows if r["year"] == year]
                          for key, rows in tables.items()}, year)
    jumps = step.events(data["fills"])
    curve = list(step.cells(data["nav"], jumps))
    last, line = data["last"], data["linear_last"]
    valid = step.clip(curve, last)
    args = curve, valid, last, data["slope"], line
    pairs: list[dict] = [step.pair_row(year, k, *args) for k in model.PAIRS]
    leaders = step.leader_row(year, *args)
    controls = check_points(data, curve)
    blockers = []
    if last is not None:
        for m in model.MODELS:
            packets = data["books"][m]
            model.require(not model.condition(packets, last)[1], "Проверка правого конца")
            if last < model.MAX:
                blockers.extend(model.condition(packets, last, right=True)[1])
        model.require(last == model.MAX or (last in jumps and blockers), "Нет препятствия справа")
        for r in pairs:
            for field in ("min", "max"):
                v = direct(data, r[field+"_bp"])
                model.require(v[r["pair"][0]]-v[r["pair"][2]] == r[field+"_micro"], "Свидетель")
    when, reasons = first_problem(blockers)
    leaders.update(cash_slack_at_micro=None, cash_slack_right_micro=None)
    if when and last is not None:
        for m in model.MODELS:
            for p, rows in data["books"][m]:
                if p["signal"] == when and (when, m+"/CASH") in blockers:
                    previous = [u for u in data["books"][m] if u[0]["execution"] < when]
                    slack = int(p["cash_micro"])-int(p["reserve_micro"])
                    leaders.update(cash_slack_at_micro=slack-model.condition(previous, last)[0],
                                   cash_slack_right_micro=slack-model.condition(previous, last, True)[0])
    leaders.update(domain_status=data["status"], linear_domain_status=data["linear_status"],
                   first_date_right=when, obstacles_right=reasons,
                   distinct_jumps=len(jumps),
                   common_multi_book_jumps=sum(len(j) > 1 for b, j in jumps.items()
                                               if last is not None and b < last))
    for row in pairs:
        row.update(domain_status=data["status"], linear_domain_status=data["linear_status"])
    return dict(pairs=pairs, leaders=[leaders], continuous=data["lines"],
                changes=step.changes(year, curve, last), orders=step.orders(year, curve, last),
                checks=controls)


def summary(results):
    known = sum(r["recorded"] for r in results["continuous"])
    missing = sum(r["unknown"] for r in results["continuous"])
    status = "OK" if all(r["last_bp"] is not None and r["linear_last_bp"] is not None
                         for r in results["leaders"]) else "UNKNOWN"
    info: dict = dict(role="astra", base=BASE, manifest_sha256=PIN, status=status,
                years=results["leaders"], recorded=known, unknown=missing,
                intervals_including_zero=sum(r["cells_all"] for r in results["leaders"]),
                changes=len(results["changes"]), market_execution="UNKNOWN",
                available_cash="UNKNOWN", adaptive_result="UNKNOWN", trading_run="STOP",
                limits=["Прежняя версия США на разработке, отдельные годовые старты",
                        "Поправка только на записанных количествах, все покупки в резерве",
                        "Вне общей области только арифметическое продолжение"])
    if status == "UNKNOWN":
        info["unknown_prior"] = [
            dict(year=r["year"], signal=r["first_obstacle"], reasons=r["reasons"])
            for r in results["checks"] if r["bp"] == 0 and "UNKNOWN" in r["reasons"]]
    return info


def run(root, out):
    from astra_text import section
    tables = load(root)
    annual = [solve_year(tables, year) for year in YEARS]
    results = {name: [r for part in annual for r in part[name]] for name in annual[0]}
    info = summary(results)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in results.items():
        with (out/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out/"summary.json").write_text(json.dumps(info, default=str, ensure_ascii=False,
                                                indent=2, sort_keys=True)+"\n", encoding="utf-8")
    (out/"section.md").write_text(section(results, info), encoding="utf-8")
    return info


if __name__ == "__main__":
    print(run(Path(sys.argv[1]), Path(sys.argv[2]))["status"])
