"""Статическая сборка Astra R85 из корня частичной копии."""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bound

BASE = "8877743493ab263c1388b2952ccb81dbcd6333aa"
MANIFEST = "2a5d3243d97e4a1dc38a52251ef7452cf66281f6d1ec7409fba94bafb36c838d"
REVIEWS = Path("research/hq_reviews")
YEARS = ("2019", "2021")


def verify(root):
    path = root / REVIEWS / "r85/astra.sha256"
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != MANIFEST:
        raise ValueError("astra.sha256")
    for line in raw.decode().splitlines():
        expected, name = line.split("  ")
        file = root / name
        if file.resolve() != file or sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(name)


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON key")
    return result


def read_rows(file):
    with file.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def inputs(root):
    base = root / REVIEWS
    windows = read_rows(base / "r82/shared/schedule.csv")
    calendar = read_rows(base / "r82/shared/calendar.csv")
    keys = [(w["year"], w["signal"]) for w in windows]
    signals = [(w["year"], w["date"]) for w in calendar if w["signal"] == "1"]
    if keys != signals or len(set(keys)) != 24:
        raise ValueError("signal calendar")
    for year in YEARS:
        path = base / f"r81/shared/signals_{year}.json"
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        dated = [w for w in windows if w["year"] == year]
        if len(dated) != 12 or sorted(data) != [w["signal"] for w in dated]:
            raise ValueError(f"{year}/snapshot dates")
        for w in dated:
            yield w, data[w["signal"]]


def request(window, model, snapshot) -> dict:
    """Только собственная запись сигнала, без последующих прогнозов."""
    doc = snapshot.get("forecast") if type(snapshot) is dict else None
    ids = doc.get("ids") if type(doc) is dict else None
    return dict(year=window["year"], signal=window["signal"], date=window["signal"],
                model=model, schedule=window, active=ids, snapshot=snapshot)


def collect(entries):
    rows, checks, issues = [], [], []
    for window, data in entries:
        for model, method in bound.METHOD.items():
            reply = bound.analyze(request(window, model, data.get(method)))
            if reply["status"] == "STOP":
                issues.extend(dict(status="STOP", **item) for item in reply["issues"])
                continue
            rows.extend(reply["rows"])
            checks.extend(reply["checks"])
    rows.sort(key=lambda r: tuple(r[k] for k in ("year", "signal", "security_id", "model", "variant")))
    checks.sort(key=lambda r: tuple(r[k] for k in ("year", "signal", "model", "variant")))
    return rows, checks, issues


def table(out, name, fields, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def build(root, out):
    from report import compare, describe, section

    out.mkdir(parents=False, exist_ok=False)
    meta: dict = dict(base_sha=BASE, input_manifest_sha256=MANIFEST, role="astra",
                domain="US_STATIC_FORECAST_ONLY", market_result="UNKNOWN",
                decisions=0, optimizer_calls=0, trades=0)
    try:
        verify(root)
        rows, checks, issues = collect(inputs(root))
    except (OSError, ValueError) as err:
        key = Path(err.filename).name if isinstance(err, OSError) and err.filename else str(err)
        rows, checks, issues = [], [], [dict(status="STOP", key=key, reason="INPUT_INTEGRITY")]
    table(out, "issues.csv", ["status", "key", "reason"], issues)
    table(out, "bounds.csv", bound.FIELDS + bound.EXTRA, rows)
    table(out, "checks.csv", "year signal model variant separate_sha256 once_sha256 floor_separate floor_once".split(), checks)
    if issues:
        meta.update(status="STOP", issues=issues, rows=len(rows))
        text = "# STOP\n\nНеполный вход, сводное сравнение UNKNOWN. Ключи и причины указаны в issues.csv\n"
    else:
        pairs, dates = compare(rows)
        table(out, "pairs.csv", list(pairs[0]), pairs)
        table(out, "signals.csv", list(dates[0]), dates)
        meta.update(describe(rows, checks, pairs, dates))
        text = section(meta)
    (out / "summary.json").write_text(json.dumps(meta, ensure_ascii=False, sort_keys=True,
                                                allow_nan=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")
    hashes = [f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(hashes), encoding="utf-8")
    return meta["status"]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_DIRECTORY")
    status = build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(status)
    raise SystemExit(0 if status == "OK" else 2)
