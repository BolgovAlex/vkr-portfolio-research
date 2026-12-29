"""Автономная сборка фрагмента главы и материалов защиты"""

import csv
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analysis as calc
import chapter
import evidence
import figure

BASE = "7e69b4bca9210f83af78c988bae65ef8da7e8334"
MANIFEST = "research/hq_reviews/r96/astra.sha256"
PIN = "29f3915840834c34967c79be384362b091ab6faa734a7bcfb38dd387baeccdbe"
LIMITS = [
    "Условные доходности с начисленными правами на данных разработки США",
    "Связанные пропуски ограничивают оценку на прежних датах, точность переноса UNKNOWN",
    "Вклад начала и конца года определен только в сумме по опубликованным округленным данным",
    "Использована прежняя версия счетов. Фактическое исполнение, годовой риск и допуск S01 остаются UNKNOWN",
]


def checked(root, path, digest):
    data = (root / path).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"STOP: SHA-256 {path}")
    return data.decode("utf-8")


def load(root, issues):
    try:
        manifest = checked(root, MANIFEST, PIN)
    except FileNotFoundError:
        issues.append("UNKNOWN: нет описи")
        return {}
    except ValueError as error:
        issues.append(str(error))
        return {}
    pins = {path: digest for digest, path in (line.split() for line in manifest.splitlines())}
    sources = {}
    for n, names in ((89, ("dates", "comparison")), (90, ("pairs", "summary")),
                     (95, ("comparison", "years"))):
        folder = f"research/hq_reviews/r{n}/acceptance"
        path = folder + "/CHAPTER.md"
        try:
            checked(root, path, pins[path])
            group = []
            for name in names:
                path = f"{folder}/output/{name}.csv"
                group.append(list(csv.DictReader(io.StringIO(checked(root, path, pins[path])))))
            sources[n] = group
        except FileNotFoundError:
            issues.append("UNKNOWN: нет " + path)
        except ValueError as error:
            issues.append(str(error))
    return sources


def calculate(sources):
    tables = {}
    if 89 in sources:
        tables["forecast"] = calc.forecast_panel(*sources[89])
    if 90 in sources:
        tables["selection"] = calc.money_panel(*sources[90])
        pairs = sources[90][0]
        if 89 in sources:
            dates = sources[89][0]
            tables["alignment"], groups = calc.align(dates, pairs)
            tables["forecast"].extend(groups)
            tables["example"] = [calc.worked_example(dates, pairs)]
        if 95 in sources:
            tables["calendar"] = calc.calendar_panel(sources[95][0], sources[95][1], pairs)
    return tables


def summary(tables, issues):
    status = "OK" if not issues else ("PARTIAL" if tables else "STOP")
    findings = {}
    if "forecast" in tables:
        f = next(row for row in tables["forecast"] if row["group"] == "ALL")
        findings["forecast"] = {k: evidence.number(f[k]) for k in (
            "dates", "known", "missing", "gap_pp", "brier_gap", "lo", "hi",
            "better_rank", "worse_score")}
    if "selection" in tables:
        for r in tables["selection"]:
            if r["year"] != "ALL":
                continue
            item = {k: evidence.number(r[k]) for k in (
                "mean_bp", "selected_mean_bp", "omitted_mean_bp", "omitted_contrib_bp")}
            if "calendar" in tables:
                values = [c["monthly_bp"] for c in tables["calendar"] if c["pair"] == r["pair"]]
                item["full_calendar_month_bp"] = evidence.number(calc.mean(values))
            findings[r["pair"]] = item
    return dict(role="astra", status=status, base=BASE, manifest_sha256=PIN, findings=findings,
                limits=LIMITS, issues=issues, s01="UNKNOWN", annual_risk="UNKNOWN")


def write_csv(out, name, rows):
    with (out / (name+".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: evidence.number(v) for k, v in row.items()})


def run(root, out):
    issues = []
    tables = calculate(load(root, issues))
    report = summary(tables, issues)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_csv(out, name, rows)
    claims = evidence.claims(tables)
    if not claims:
        claims.append(dict(id="astra_001", scope="FORECAST", period=evidence.SPAN,
                           metric="brier_gap", value="UNKNOWN", unit=evidence.SCORE,
                           source_path="research/hq_reviews/r89/acceptance/output/comparison.csv",
                           source_key="year=ALL,field=b_minus_h", limit=" ".join(issues)))
    write_csv(out, "claims", claims)
    if issues:
        message = str(report["status"]) + "\n\n" + "\n\n".join(issues) + "\n"
        texts = {"manuscript.md": message, "defense.md": message}
    else:
        texts = {"manuscript.md": chapter.manuscript(tables), "defense.md": chapter.defense(tables),
                 "selection.svg": figure.figure(*chapter.views(tables))}
    texts["summary.json"] = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)+"\n"
    for filename, body in texts.items():
        (out / filename).write_text(body, encoding="utf-8")
    return report


if __name__ == "__main__":
    print(run(Path(sys.argv[1]), Path(sys.argv[2]))["status"])
