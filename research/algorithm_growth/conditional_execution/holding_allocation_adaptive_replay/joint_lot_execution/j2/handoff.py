"""Привязка полной заморозки J2 к источнику, коду и внешней квитанции."""

import json
from hashlib import new, sha256
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from platform import machine, python_version, system
from re import fullmatch
from subprocess import check_output
from uuid import uuid4

from .. import handoff as a2
from ..reproduce import HERE, REPO, check_inputs, checksum

FILES = a2.FILES
AWAITING_REVIEW = a2.AWAITING_REVIEW
SCHEMA = "p37-j2-handoff-v2"
REVIEW_KIND = "p37-j2-independent-recalculation-v2"
JOURNAL = "candidates.jsonl"
SYNTHETIC = "synthetic"
ARCHIVE = "p19-mode1-base"
ARCHIVE_TEST = "p19-mode1-base-fixture"
SYNTHETIC_SUPPORT = ("test_joint.py", "test_review_a2.py")
payload = a2.payload
digest = a2.digest
read_json = a2.read_json
write_receipt = a2.write_receipt
save_second_inputs = a2.save_second_inputs

PINS = {
    "PROTOCOL.md": "943b67a85fb0bd6b9dc0b6d33a59ba9362f1eafb25ca05c4cfb6a1bb4aef5d74",
    "hq_r5/PROTOCOL_J2.md": "a8145d937f9661920d711d27321b8a201a4a035dce7c150d4f52f4acb53c8705",
    "manifest.json": "98264fb57a71657d000af4a720d9b8dd8751ad44d496afe312f72cbb6bb5407f",
}
CODE_FILES = (
    *a2.CODE_FILES,
    "hq_r5/PROTOCOL_J2.md",
    "j2/manifest.json",
    "j2/manifest_c21.json",
    "j2/handoff.py",
    "j2/run.py",
    "j2/review.py",
    "j2/selection.py",
    "j2/traversal.py",
    "h2/run.py",
    "h2/study.py",
    *SYNTHETIC_SUPPORT,
)


def _git(repo, *args):
    return check_output(["git", "-C", str(repo), *args], text=True)


def _tracked_sources(repo, area, names):
    commit = _git(repo, "rev-parse", "HEAD").strip()
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Для привязки J2 нужна чистая отслеживаемая рабочая копия")
    prefix = area.relative_to(repo)
    paths = {name: (prefix / name).as_posix() for name in names}
    entries = {}
    for entry in _git(repo, "ls-tree", "-z", "-r", commit, "--", *paths.values()).split(
        "\0"
    ):
        if entry:
            header, path = entry.split("\t")
            mode, kind, object_id = header.split()
            if kind == "blob" and mode in ("100644", "100755"):
                entries[path] = object_id
    algorithm = _git(repo, "rev-parse", "--show-object-format").strip()
    hashes = {}
    for name, path in paths.items():
        if path not in entries:
            raise ValueError(f"Файл J2 отсутствует в HEAD: {name}")
        raw = (area / name).read_bytes()
        object_id = new(algorithm, f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if object_id != entries[path]:
            raise ValueError(f"Файл J2 расходится с HEAD: {name}")
        hashes[name] = sha256(raw).hexdigest()
    return commit, hashes


def code_identity():
    commit, hashes = _tracked_sources(REPO, HERE, CODE_FILES)
    for name, expected in PINS.items():
        if hashes[name] != expected:
            raise ValueError(f"Разошелся закрепленный SHA-256 {name}")
    package = __package__.removesuffix(".j2")
    paths = {
        package + "." + ".".join(Path(name).with_suffix("").parts): HERE / name
        for name in CODE_FILES
        if name.endswith(".py")
    }
    parent = package.rpartition(".")[0]
    paths[parent + ".marked_budget_frontier.search"] = (
        HERE.parent / "marked_budget_frontier/search.py"
    )
    imports = {}
    for module, path in paths.items():
        if path.name in SYNTHETIC_SUPPORT:
            actual = getattr(find_spec(module), "origin", None)
        else:
            actual = getattr(import_module(module), "__file__", None)
        if actual is None or Path(actual).resolve() != path.resolve():
            raise ValueError(f"Расходится путь импорта J2: {module}")
        imports[module] = path.relative_to(REPO).as_posix()
    return {
        "schema": SCHEMA,
        "commit": commit,
        "sha256": hashes,
        "imports": imports,
        "environment": {
            "python": python_version(),
            "system": system(),
            "machine": machine(),
            "a2_manifest_sha256": hashes["manifest.json"],
        },
    }


def checked_identity():
    identity = code_identity()
    check_inputs()
    return identity


def _provenance(source):
    if source == ARCHIVE:
        return {
            "tape": "P19",
            "mode": 1,
            "policy": "base",
            "parent": "P23",
            "input_manifest_sha256": PINS["manifest.json"],
        }
    if source == ARCHIVE_TEST:
        return {"tape": "synthetic", "contract": "P19 mode 1 base"}
    if source == SYNTHETIC:
        return {"tape": "synthetic", "contract": "C2"}
    raise ValueError("Неизвестный источник ленты J2")


def _check_source(record, source):
    actual = record.get("source")
    if (source is not None and actual != source) or record.get(
        "provenance"
    ) != _provenance(actual):
        raise ValueError("Расходится происхождение ленты J2")
    return actual


def start_attempt(out, identity, phase, *, source=SYNTHETIC):
    if phase != "freeze" and (phase != "resume" or source != SYNTHETIC):
        raise ValueError("Фаза не разрешена для этого источника J2")
    write_receipt(
        out,
        "attempt",
        {
            "id": uuid4().hex,
            "schema": SCHEMA,
            "source": source,
            "provenance": _provenance(source),
            "code": identity,
            "phase": phase,
        },
    )


def _is_sha256(value):
    return isinstance(value, str) and fullmatch(r"[a-f0-9]{64}", value) is not None


def _check_file(path, expected):
    if not _is_sha256(expected) or checksum(path) != expected:
        raise ValueError(f"SHA-256 заморозки J2 расходится: {path.name}")


def _check_pins(out, identity, expected, *, source=None):
    from .traversal import COUNTER_VERSION

    if (
        not isinstance(expected, dict)
        or expected.get("schema") != SCHEMA
        or expected.get("code") != identity
        or expected.get("counter_version") != COUNTER_VERSION
    ):
        raise ValueError("Заморозка относится к другому коду или формату J2")
    _check_source(expected, source)
    hashes = expected.get("files_sha256")
    if not isinstance(hashes, dict) or set(hashes) != set(FILES):
        raise ValueError("Неполный комплект файлов заморозки J2")
    _check_journal_metadata(out, expected)
    _check_file(out / "attempt.json", expected.get("attempt_sha256"))
    for name in FILES:
        _check_file(out / name, hashes[name])


def check_journal(out, expected, *, required=True):
    if required is not True:
        raise ValueError("Канонический перечень обязателен для заморозки J2")
    _check_file(out / JOURNAL, expected)


def _check_journal_metadata(out, expected):
    from .selection import CANONICAL_VERSION

    fingerprint = expected.get("candidate_sha256")
    rows = expected.get("canonical_rows")
    size = expected.get("canonical_bytes")
    if (
        not _is_sha256(fingerprint)
        or expected.get("canonical_version") != CANONICAL_VERSION
        or type(rows) is not int
        or rows < 1
        or type(size) is not int
        or size <= rows
    ):
        raise ValueError("Нет полных метаданных канонического перечня J2")
    journal = out / JOURNAL
    actual_size = 0
    lines = 0
    last = b""
    hasher = sha256()
    with journal.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            actual_size += len(chunk)
            lines += chunk.count(b"\n")
            last = chunk[-1:]
            hasher.update(chunk)
        if hasher.hexdigest() != fingerprint:
            raise ValueError(f"SHA-256 заморозки J2 расходится: {JOURNAL}")
        if actual_size != size or lines != rows + 1 or last != b"\n":
            raise ValueError(f"Размер или число строк J2 расходится: {JOURNAL}")
        stream.seek(0)
        header = json.loads(stream.readline())
    if (
        type(header) is not list
        or len(header) != 2
        or header[0] != CANONICAL_VERSION
        or type(header[1]) is not list
        or not header[1]
        or not all(isinstance(name, str) and name for name in header[1])
        or header[1] != sorted(set(header[1]))
    ):
        raise ValueError(f"Расходится заголовок канонического перечня: {JOURNAL}")


def binding(out, identity, *, source=None):
    from .selection import CANONICAL_VERSION
    from .traversal import COUNTER_VERSION, SearchLimits

    # При создании комплекта ожидаемый отпечаток еще хранится во второй заявке
    if not (out / JOURNAL).is_file():
        raise FileNotFoundError(out / JOURNAL)
    attempt = read_json(out / "attempt.json")
    actual_source = _check_source(attempt, source)
    if (
        attempt.get("schema") != SCHEMA
        or not isinstance(attempt.get("id"), str)
        or fullmatch(r"[a-f0-9]{32}", attempt["id"]) is None
    ):
        raise ValueError("Попытка не относится к новой заморозке J2")
    base = a2.binding(out, identity)
    selection = read_json(out / "second-decision.json")["selection"]
    rows = selection.get("canonical_rows")
    work = selection.get("work")
    limits = SearchLimits()
    if (
        selection.get("complete") is not True
        or selection.get("status") not in {"selected", "no_robust_candidate"}
        or selection.get("counter_version") != COUNTER_VERSION
        or type(rows) is not int
        or not 1 <= rows <= limits.vectors
        or type(work) is not int
        or not rows + 2 <= work <= limits.work
        or type(selection.get("enumerated_vectors")) is not int
        or rows != selection.get("enumerated_vectors")
        or selection.get("canonical_version") != CANONICAL_VERSION
    ):
        raise ValueError("Нет завершенного канонического перечня J2")
    result = {
        **base,
        "schema": SCHEMA,
        "attempt_id": attempt["id"],
        "source": actual_source,
        "provenance": attempt["provenance"],
        "counter_version": COUNTER_VERSION,
        "candidate_sha256": selection.get("canonical_sha256"),
        "canonical_rows": rows,
        "canonical_version": selection["canonical_version"],
        "canonical_bytes": selection.get("canonical_bytes"),
    }
    _check_journal_metadata(out, result)
    return result


def sealed(out, identity, *, source=None):
    result_path = out / "result.json"
    result_sha256 = checksum(result_path)
    result = read_json(result_path)
    expected = result.get("handoff")
    if result.get("status") != AWAITING_REVIEW:
        raise ValueError("Нет полной заморозки J2")
    _check_pins(out, identity, expected, source=source)
    if result.get("source") != expected.get("source"):
        raise ValueError("Расходится источник в итоговой квитанции J2")
    actual = binding(out, identity, source=source)
    if actual != expected or checksum(result_path) != result_sha256:
        raise ValueError("Изменился пакет заморозки J2")
    return {**actual, "result_sha256": result_sha256}


def review_receipt(bound):
    return {"kind": REVIEW_KIND, "status": "passed", "binding": bound}


def require_review(frozen, receipt_path, identity, *, source=None):
    receipt_sha256 = checksum(receipt_path)
    receipt = read_json(receipt_path)
    if receipt.get("kind") != REVIEW_KIND or receipt.get("status") != "passed":
        raise ValueError("Требуется внешняя квитанция пересчета J2")
    expected = receipt.get("binding")
    if not isinstance(expected, dict) or expected.get("code") != identity:
        raise ValueError("Внешняя квитанция J2 относится к другому пакету или коду")
    _check_source(expected, source)
    _check_file(frozen / "result.json", expected.get("result_sha256"))
    actual = sealed(frozen, identity, source=source)
    if receipt != review_receipt(actual) or checksum(receipt_path) != receipt_sha256:
        raise ValueError("Внешняя квитанция J2 относится к другому пакету или коду")
    return actual


def verify_replayed_files(out, expected):
    a2.verify_replayed_files(out, expected)
    _check_journal_metadata(out, expected)
