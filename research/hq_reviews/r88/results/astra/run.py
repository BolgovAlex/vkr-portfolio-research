"""R88 Astra, статическое сравнение без доступа к сети"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chapter import section
from metrics import analyze, cta_statistics, day
from panel import KEY, METHODS, indexed, key, known_panel, transfer_panel

BASE = "87e457c4bdab16c382b648de9e16c4ba718dc0ac"
MANIFEST = "38496f951c50d33c071756c388630090a317324bb899206b0dcc7489a92b0f2a"


def printed(value):
    return format(value, ".9f") if isinstance(value, Q) else value


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: printed(v) for k, v in row.items()})


def exceptions(known, priority):
    """Отдельный перечень ограничений с сохранением статусов предоставленных входов"""
    issues = []
    for row in known:
        if row["status"] != "OK":
            issues.append(dict(zip(KEY, key(row)), method=row["method"], scope="MASK",
                               status=row["status"], reason=row["reason"]))
    for row in priority:
        entry = dict(zip(KEY, key(row)), method=row["method"])
        issues.append(entry | dict(scope="EVENT_R82", status=row["r82_status"],
                                   reason="UNRESOLVED_CASH_AMOUNT_OR_PAYMENT"))
        if row["status"] != "OK":
            issues.append(entry | dict(scope="TRANSFER_EX", status=row["status"], reason=row["reason"]))
        if row["cta_reason"]:
            issues.append(entry | dict(scope="CTA_ERROR", status="UNKNOWN", reason=row["cta_reason"]))
    return sorted(issues, key=lambda x: (*key(x), x["method"], x["scope"]))


def loss_causes(known, method):
    losses = [r for r in known if r["method"] == method and r["result"] == "LOSS"]
    lower = sum(r["estimate_cents"] <= r["truth_cents"] for r in losses)
    return dict(at_or_below_close=lower, overshoot_from_above=len(losses) - lower)


def summary(known, priority, scores, bounds, cta):
    first = [x for x in priority if x["method"] == "PREV"]
    return dict(
        base_sha=BASE, manifest_sha256=MANIFEST, role="astra", market="US",
        scope="RETROSPECTIVE_ONLY", status="CONDITIONAL", multiplier=1,
        known=dict(keys=len(set(map(key, known))), dates=len(set(map(day, known))),
                   rows=len(known), status_counts=Counter(x["status"] for x in known),
                   losses_by_cause={m: loss_causes(known, m) for m in METHODS}),
        scores=scores,
        stability=dict(trials=sum(g["groups"] for g in bounds),
                       sign_changes=[g for g in bounds if g["changes"]],
                       pooled_peers=[g for g in bounds if g["year"] == "ALL" and g["method"] == "PEERS"]),
        transfer=dict(keys=len(first), dates=len(set(map(day, first))), rows=len(priority),
                      with_model_rate=sum(x["model_rate_usd"] is not None for x in first),
                      with_cta=sum(x["cta_cents"] is not None for x in first),
                      r82_keys=Counter(x["r82_status"] for x in first),
                      r86_keys=Counter(x["price_status_r86"] for x in first),
                      status_counts=Counter(x["status"] for x in priority),
                      missing=Counter(x["reason"] for x in priority if x["reason"]),
                      cta_scores=cta),
        limits=dict(official_close_priority="UNKNOWN", independent_validation="UNKNOWN",
                    holding="UNKNOWN", signal_availability="UNKNOWN", execution="UNKNOWN",
                    payment="UNKNOWN", cash_availability="UNKNOWN", portfolio_use="STOP"))


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Output must be an absolute path")
    hq = root / "research/hq_reviews"
    events = indexed(hq / "r82/shared/events.csv")
    known = known_panel(hq, events)
    scores, bounds, omitted = analyze(known)
    priority, nee = transfer_panel(hq, events, set(map(key, known)))
    cta = list(cta_statistics(priority))
    report = summary(known, priority, scores, bounds, cta)
    text = section(report, bounds, nee, priority)
    out.mkdir()
    for name, rows in (
        ("masked", known), ("scores", scores), ("stability", bounds), ("leave_one_out", omitted),
        ("priority", priority), ("cta", cta), ("nee", nee), ("exceptions", exceptions(known, priority)),
    ):
        write_table(out / (name + ".csv"), rows)
    (out / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False,
                                                  sort_keys=True, default=printed) + "\n", encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
