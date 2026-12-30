"""Повтор Sol 1 на опубликованной таблице численностей R110."""

import csv
import gzip
import io
import json
import sys
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from report import section
from study import analyze, read_series


REVISION = "d9972a13ce8cf3ef0d4a2895d3c919af515b03db"
R110 = Path("research/hq_reviews/r110")
SOURCE = R110 / "shared/series.csv"
MANIFEST = R110 / "sol_1.sha256"


def digest(path):
    if not path.is_file():
        raise ValueError(f"UNKNOWN: отсутствует {path.name}")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def manifest(repo):
    path = repo / MANIFEST
    manifest_hash = digest(path)
    entries = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        expected, separator, name = line.partition("  ")
        if not separator or len(expected) != 64 or name in entries:
            raise ValueError("STOP: неверная строка описи входов R110")
        entries[name] = expected
    return manifest_hash, entries


def write_csv(out, name, rows):
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=tuple(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data = content.getvalue().encode("utf-8")
    compressed = name == "witnesses"
    path = out / (f"{name}.csv.gz" if compressed else f"{name}.csv")
    if compressed:
        with path.open("wb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as zipped:
            zipped.write(data)
    else:
        path.write_bytes(data)


def run(repo, out):
    out.mkdir(parents=True)
    artifact = dict(
        revision=REVISION, python="CPython 3.13.2",
        units=dict(count="issues or signals by column", horizon="monthly transitions", t="signal index"),
        scope=dict(data="PUBLISHED_COUNTS", market_run="STOP", historical_labels_available="UNKNOWN",
                   verified_market_years=0, next_transition_after_last="UNKNOWN"),
    )
    try:
        manifest_hash, entries = manifest(repo)
        artifact["input_manifest_sha256"] = manifest_hash
        path = repo / SOURCE
        source_hash = digest(path)
        if entries.get(SOURCE.as_posix()) != source_hash:
            raise ValueError("STOP: контрольная сумма series.csv расходится с описью")
        artifact["series_sha256"] = source_hash
        fs, ks, dates = read_series(path)
        tables, receipt = analyze(fs, ks)
        for name, rows in tables.items():
            write_csv(out, name, rows)
        artifact.update(status="OK", **receipt)
        chapter = section(receipt, dates)
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        artifact.update(status=status, reason=str(error))
        chapter = f"# Границы сплошной истории выпуска\n\n{error}\n"
    (out / "summary.json").write_text(
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(chapter, encoding="utf-8")
    return 0 if artifact["status"] == "OK" else 2


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <новый каталог результата>")
    raise SystemExit(run(Path(sys.argv[1]), Path(sys.argv[2])))
