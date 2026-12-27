"""Воспроизводимая статическая часть и применение к кварталу США"""
import csv
import hashlib
import json
import sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as a

BASE = "a078041f809e97ed50f547a9735e13ae5aefe3a3"
STUDY = Path("research/hq_reviews/r62")
ZONES = ("below", "between", "above")


def verify(root):
    a.need(root.resolve() == HERE.parents[4], "ROOT", "WORKTREE")
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, path = line.split()
        a.need(hashlib.sha256((root / path).read_bytes()).hexdigest() == sha, path, "SHA256")


def decompose(panel):
    detail, gaps = [], []
    for row in panel:
        key = {k: row[k] for k in ("signal", "entry", "exit", "security_id")}
        if not row["y_exact"]:
            _, _, lo, hi = a.score(row)
            gaps.append(dict(**key, status="UNKNOWN", reason=row["reasons"],
                             lower_bp=lo * a.BP, upper_bp=hi * a.BP))
            continue
        y = Q(row["y_exact"])
        for level, params in zip(a.LEVELS, a.parameters(row), strict=True):
            h, b, t = params
            detail.append(dict(**key, level=level, y_exact=str(y), q_history=h,
                               q_boosted=b, **a.parts(y, h, b, t)))
    return detail, gaps


def segment(rows, pairs, denominator):
    def total(field):
        return sum((r[field] for r in rows), Q())
    up = sum(r["shift"] > 0 for r in rows)
    down = sum(r["shift"] < 0 for r in rows)
    k = Q(a.BP, 3 * denominator)
    return dict(n=len(rows), up=up, down=down, unchanged=len(rows) - up - down,
                mean_shift_bp=a.BP * total("shift") / len(rows) if rows else None,
                abs_change_bp=k * (total("abs_boosted") - total("abs_history")),
                symmetric_bp=k * total("symmetric"), asymmetry_bp=k * total("asymmetry"),
                contribution_bp=k * total("delta"),
                within_bp=Q(a.BP, 3 * pairs) * total("delta"),
                known_over_176_bp=Q(a.BP, 3 * 176) * total("delta"))


def equal_weight():
    groups = list(a.frames(a.calendar(a.LIMIT)[1]))
    panel = [r for g in groups for r in g]
    a.need(len(groups) == 11 and len(panel) == 176, "calendar", "SIZE")
    detail, gaps = decompose(panel)
    denom = len(panel) - len(gaps)
    equal, zones = [], []
    for group in [*groups, panel]:
        entry = group[0]["entry"] if group is not panel else "ALL"
        sample = [r for r in detail if entry == "ALL" or r["entry"] == entry]
        n, paired = len(group), len(sample) // 3
        h, b = [sum((r[k] for r in sample), Q()) * a.BP / 3 for k in ("history", "boosted")]
        lo, hi = [sum((r[k] for r in gaps if entry == "ALL" or r["entry"] == entry), Q())
                  for k in ("lower_bp", "upper_bp")]
        delta = (b - h) / paired
        equal.append(dict(entry=entry, keys=n, known=paired, missing=n - paired,
                          paired_history_bp=h / paired, paired_boosted_bp=b / paired,
                          paired_delta_bp=delta, known_over_all_bp=(b - h) / n,
                          lower_bp=(b - h + lo) / n, upper_bp=(b - h + hi) / n))
        for level in a.LEVELS:
            observations = [r for r in sample if r["level"] == level]
            for zone in (*ZONES, "all"):
                subset = [r for r in observations if zone == "all" or r["zone"] == zone]
                zones.append(dict(entry=entry, level=level, zone=zone,
                                  **segment(subset, paired, denom)))
        a.need(sum(r["within_bp"] for r in zones if r["entry"] == entry
                   and r["zone"] != "all") == delta, entry, "SUM")
    return dict(equal=equal, zones=zones, detail=detail, missing=gaps)


def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def write_table(out, name, rows):
    fields = list(rows[0]) if rows else [
        "signal", "entry", "exit", "model", "security_id", "shares", "cents", "value_micro", "nav_micro", "weight"]
    a.need(bool(rows) or name == "inactive", name, "EMPTY")
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(a.encode(rows))


def run(root, out):
    import chapter
    import synthetic
    verify(root)
    a.need(not out.exists(), "OUT", "EXISTS")
    quarter = a.analyze(root / STUDY / "fixed", "2020-03-31")
    a.need(quarter["status"] == "OK" and quarter["summary"]["intervals"] == 2,
           "quarter", str(quarter["issues"]))
    static = equal_weight()
    section, svg = chapter.build(static, quarter)
    summary = dict(version="R62-astra-1", source_sha=BASE,
                   inputs_sha256=digest(HERE / "inputs.sha256"), scope="US_STATIC_DEVELOPMENT",
                   direction="boosted_market - history", unit="bp of mean quantile loss",
                   quarter={k: v for k, v in quarter.items() if k != "rows"},
                   equal_11=static["equal"][-1],
                   exact_bounds_bp=[str(static["equal"][-1][k]) for k in ("lower_bp", "upper_bp")],
                   labels=dict(status="UNKNOWN", issues=[
                       {"key": r["signal"] + "/" + r["security_id"], "reason": r["reason"]}
                       for r in static["missing"]] + [{"key": "2020-12-01/16", "reason": "NO_NEXT_EXIT"}]),
                   annual=dict(status="STOP", slots=72, permission="NOT_GRANTED", used=0,
                               issues=[dict(key="market_path", reason="NO_ADMISSION")]),
                   release_time="UNKNOWN", event_completeness="UNKNOWN", strategy_effect="UNKNOWN")
    out.mkdir(parents=True)
    for name, rows in {**static, **quarter["rows"]}.items():
        write_table(out, name, rows)
    (out / "summary.json").write_text(json.dumps(a.encode(summary), indent=2, sort_keys=True) + "\n")
    (out / "section.md").write_text(section, encoding="utf-8")
    (out / "figure.svg").write_text(svg, encoding="utf-8")
    (out / "synthetic.json").write_text(json.dumps(synthetic.example(), indent=2, sort_keys=True) + "\n")
    checks = "".join(f"{digest(f)}  {f.name}\n" for f in sorted(out.iterdir()))
    (out / "sha256.txt").write_text(checks, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUT")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except a.Problem as error:
        print(json.dumps({"status": error.status, "issues": [error.issue]}))
        raise SystemExit(1)
    print("OK")
