"""Воспроизводимые таблицы R103 Astra. Пример и архив обрабатываются раздельно"""

from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import Stop, inputs, panel, past_counts, read
from horizons import analyze, origins, percent
from lab import boundaries, cases

BASE = "30aab08ef3d072174b981a27ac89838aca43eb7d"
MANIFEST = "95da3c6e0b19cbfd45acbfd51646b0f5d600a0db814d6c2cd51060e0cc9d0b7e"


def verify(root):
    folder = root / "research/hq_reviews/r103"
    manifest = folder / "astra.sha256"
    if sha256(manifest.read_bytes()).hexdigest() != MANIFEST:
        raise Stop("Опись не соответствует ревизии")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split("  ")
        if sha256((root / file).read_bytes()).hexdigest() != expected:
            raise Stop(f"Не совпала версия {file}")
    return folder


def save(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def teaching(folder, out):
    # Только частоты входных кодов. Последующие цены и начисления здесь не нужны
    counts = Counter()
    for r in read(folder / "shared/test_signal.csv"):
        if (r["mark_a"], r["mark_b"]) != ("1000", "2000"):
            raise Stop("Учебные отметки")
        counts[r["h"], r["b"]] += 1
    examples = list(cases())
    tests = list(boundaries())
    if not all(r["valid"] for r in examples):
        raise Stop("Кандидат при тарифе контракта")
    save(out, "cases", examples)
    save(out, "boundary", tests)
    return dict(scope="SYNTHETIC_ONLY", joint_run="STOP", fee_bp=3,
                isolated_checks=len(examples), code_pairs=len({r["codes"] for r in examples}),
                input_h_b_counts={h + "_" + b: n for (h, b), n in sorted(counts.items())},
                uniform_fee_bracket_bp=[r["bp"] for r in tests if r["codes"] == "NN"
                                        and r["old_b"] == 4500 and r["case"] in ("bracket_low", "bracket_high")])


def study(folder, out):
    from manuscript import section

    calendar, axis, snapshots = inputs(folder)
    past = past_counts(folder, calendar, axis, snapshots)
    months, details = panel(axis, calendar, past)
    windows, losses, shifts = analyze(axis, details, past)
    records = list(origins(calendar, past))
    slices = [dict(signal=r["signal"], full_mask=r["full_mask"], rows=r["rows"],
                   p=r["p"], p_pct=percent(int(r["p"]), int(r["rows"])),
                   h60=r["h60"], h60_pct=percent(int(r["h60"]), int(r["rows"]))
                   if r["h60"] else "") for r in axis]
    for name, data in (("months", months), ("training", details), ("origins", records),
                       ("windows", windows), ("losses", losses), ("groups", shifts), ("slices", slices)):
        save(out, name, data)
    summary = dict(calendar=len(calendar), composition_months=len(snapshots),
                   decisions=len(axis), through=axis[-1]["return_month"],
                   origins=len(records), missing_history=sum(r["train60"] == "" for r in months),
                   first_required=details[0]["first"],
                   first253=calendar[details[0]["first"]]["first253"],
                   narrow_origins=[r for r in records if int(r["strict"]) < 16],
                   origin_losses=[r for r in losses if r["years"] in (25, 50)
                                  and r["scope"] == "all" and r["weighting"] == "origin"],
                   readiness=[{k: r[k] for k in ("years", "scope", "stage", "eligible", "unknown",
                                                 "thin", "ready", "first", "longest", "full_years")}
                              for r in windows if r["stage"] in ("basic", "strict")],
                   status="STATIC_ONLY", market_coverage="UNKNOWN", source_vintage="UNKNOWN",
                   security_identity="UNKNOWN", learning="STOP", trading="STOP",
                   new_market_account_years=0)
    (out / "section.md").write_text(section(summary, windows, losses, shifts, details), encoding="utf-8")
    return summary


def main(root, out):
    out.mkdir(parents=True, exist_ok=False)
    summary: dict = dict(base_sha=BASE, manifest_sha256=MANIFEST, role="astra", status="OK")
    try:
        folder = verify(root)
    except (Stop, FileNotFoundError) as exc:
        summary.update(status="STOP", reason=str(exc) if isinstance(exc, Stop) else "Missing input")
    else:
        for name, function in (("teaching", teaching), ("archive", study)):
            try:
                summary[name] = function(folder, out)
            except (ValueError, KeyError) as exc:
                summary[name] = {"status": "STOP", "reason": str(exc)}
                summary["status"] = "STOP"
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)
                                       + "\n", encoding="utf-8")
    print(summary["status"])
    return int(summary["status"] == "STOP")


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
