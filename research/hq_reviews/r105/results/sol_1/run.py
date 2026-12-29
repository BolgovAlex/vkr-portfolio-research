"""Повтор Sol 1 на закрепленных входах R105"""

import csv
import gzip
import importlib.util
import io
import json
import sys
from fractions import Fraction
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import archive
import static_study
from report import archive_section, static_section


REVISION = "c149f0d5b86a157edb05fea0cfa69230edfce191"
R105 = Path("research/hq_reviews/r105")
FIXTURE = R105 / "fixture.py"
FUNNEL = R105 / "shared/funnel.csv"
MANIFEST = R105 / "sol_1.sha256"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def manifest(repo):
    path = repo / MANIFEST
    if not path.is_file():
        raise ValueError(f"UNKNOWN: отсутствует {MANIFEST}")
    entries = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        expected, separator, name = line.partition("  ")
        if not separator or len(expected) != 64 or name in entries:
            raise ValueError("STOP: неверная строка описи входов R105")
        entries[name] = expected
    return entries


def verify(repo, entries, relative):
    file = repo / relative
    if not file.is_file():
        raise ValueError(f"UNKNOWN: отсутствует {relative}")
    if entries.get(relative.as_posix()) != digest(file):
        raise ValueError(f"STOP: контрольная сумма не совпала для {relative}")
    return file


def load_fixture(path):
    spec = importlib.util.spec_from_file_location("r105_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    return fixture


def write_csv(out, name, rows):
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=tuple(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data = content.getvalue().encode("utf-8")
    path = out / name
    if name.endswith(".gz"):
        with path.open("wb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as zipped:
            zipped.write(data)
    else:
        path.write_bytes(data)


def calculate_static(repo, out, entries):
    path = verify(repo, entries, FIXTURE)
    lots, packages, bounds = static_study.analyze(load_fixture(path))
    write_csv(out, "targets.csv.gz", lots)
    write_csv(out, "packages.csv", packages)
    write_csv(out, "lot_bounds.csv.gz", bounds)
    write_csv(out, "examples.csv", [row for row in lots if row["step"] == 0])
    result = static_study.summarize(packages, bounds)
    result["fixture_sha256"] = entries[FIXTURE.as_posix()]
    result["rows"] = dict(targets=len(lots), packages=len(packages), lot_bounds=len(bounds))
    return result, static_section(result)


def calculate_archive(repo, out, entries):
    path = verify(repo, entries, FUNNEL)
    months = archive.read_funnel(path)
    years, windows, masks = archive.analyze(months)
    write_csv(out, "funnel_months.csv", months)
    write_csv(out, "funnel_years.csv", years)
    write_csv(out, "funnel_windows.csv", windows)
    write_csv(out, "funnel_mask.csv", masks)
    result = archive.summarize(months, years, windows, masks)
    result["funnel_sha256"] = entries[FUNNEL.as_posix()]
    return result, archive_section(result)


def exact_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    sections = ["# Интервал удержания Марковица и смена доступного состава\n"]
    result = dict(
        revision=REVISION, python="CPython 3.13.2", input_manifest_sha256=None,
        units=dict(price="cents", money="micro USD", quantity="shares", weight="fraction"),
        limits=dict(
            static_account_states="SYNTHETIC_ONLY", market_execution="UNKNOWN", verified_market_years=0,
            market_run="STOP", continuous_market_result="UNKNOWN",
        ),
    )
    try:
        entries = manifest(repo)
        result["input_manifest_sha256"] = digest(repo / MANIFEST)
    except ValueError as error:
        entries = None
        result["inputs"] = dict(status=str(error).split(":", 1)[0], reason=str(error))
        sections.append(f"\n{error}\n")
    failed = entries is None
    if entries is not None:
        for name, calculation in (("static_M", calculate_static), ("archive", calculate_archive)):
            try:
                payload, chapter = calculation(repo, out, entries)
                result[name] = dict(status="OK", **payload)
                sections.append(chapter)
            except ValueError as error:
                status = str(error).split(":", 1)[0]
                result[name] = dict(status="UNKNOWN" if status == "UNKNOWN" else "STOP", reason=str(error))
                sections.append(f"\n{name} - {error}\n")
                failed = True
    sections.append(
        "\nВ TEST проверены целевые заявки на вымышленном составе до исполнения. "
        "Архив дает численность индексных кандидатов в четырех окнах. "
        "Подтвержденных лет управления портфелем на широком рынке США пока ноль, "
        "рыночный расчет STOP, фактическое исполнение и годовой результат UNKNOWN\n"
    )
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, default=exact_number) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text("".join(sections), encoding="utf-8")
    return 2 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    raise SystemExit(run(Path(sys.argv[1]), Path(sys.argv[2])))
