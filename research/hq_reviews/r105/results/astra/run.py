"""R105 Astra. Повтор из каталога описи в новый каталог без записи в исходные файлы"""

import csv
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r105")
BASE = "c149f0d5b86a157edb05fea0cfa69230edfce191"
MANIFEST = "b732c570b82337548d6bee000e6af40d3b9a46d7f2020d0da8ecab150a4dde0b"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"STOP module/{path.name}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def verify_inputs(root):
    def checked(path, expected):
        if not (root / path).is_file():
            raise ValueError(f"UNKNOWN input/{path}")
        data = (root / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"STOP sha256/{path}")
        return data

    entries = checked(REVIEW / "astra.sha256", MANIFEST).decode("utf-8").splitlines()
    for entry in entries:
        digest, name = entry.split("  ", 1)
        checked(name, digest)
    return len(entries)


def write_csv(out, name, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data = stream.getvalue().encode("utf-8")
    if len(rows) < 1000:
        (out / f"{name}.csv").write_bytes(data)
    else:
        with (out / f"{name}.csv.gz").open("wb") as file:
            with gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as zipped:
                zipped.write(data)


def main(root, out):
    inputs = verify_inputs(root)
    fixture = load(root / REVIEW / "fixture.py")
    kelly = load(HERE / "kelly.py")
    cert = load(HERE / "certificate.py")
    panels = load(HERE / "panels.py")
    result, tables = panels.study(fixture, kelly, cert)
    section = load(HERE / "chapter.py").render(result, tables)
    summary = dict(
        role="astra", revision=BASE, manifest_sha256=MANIFEST, inputs=inputs,
        runtime="CPython 3.13", model="R105 TEST", status="STATIC_ONLY",
        market_run="STOP", market_effect="UNKNOWN", verified_broad_market_years=0,
        account_replay="HQ_ONLY", missing_required_input="UNKNOWN", invalid_input="STOP",
        units=dict(micro="1/1000000 USD", cent="1/100 USD", weight="fraction of pre-fee NAV",
                   step="artificial index 0..599", shares="whole shares"),
        **result)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_csv(out, name, rows)
    (out / "summary.json").write_text(json.dumps(summary, default=str, ensure_ascii=False,
                                                indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
