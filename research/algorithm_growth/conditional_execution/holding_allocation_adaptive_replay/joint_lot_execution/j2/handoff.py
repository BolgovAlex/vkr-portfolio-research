"""Привязка шести файлов J2 к коду и внешней квитанции."""

from hashlib import new, sha256
from importlib import import_module
from pathlib import Path
from re import fullmatch
from subprocess import check_output
from uuid import uuid4

from .. import handoff as a2
from ..reproduce import HERE, REPO, check_inputs, checksum

FILES = a2.FILES
AWAITING_REVIEW = a2.AWAITING_REVIEW
SCHEMA = "p37-j2-handoff-v1"
REVIEW_KIND = "p37-j2-independent-recalculation-v1"
JOURNAL = "candidates.jsonl"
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
    "j2/handoff.py",
    "j2/run.py",
    "j2/review.py",
    "j2/selection.py",
    "j2/traversal.py",
    "test_joint.py",
    "test_review_a2.py",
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
        actual = getattr(import_module(module), "__file__", None)
        if actual is None or Path(actual).resolve() != path.resolve():
            raise ValueError(f"Расходится путь импорта J2: {module}")
        imports[module] = path.relative_to(REPO).as_posix()
    return {"schema": SCHEMA, "commit": commit, "sha256": hashes, "imports": imports}


def checked_identity():
    identity = code_identity()
    check_inputs()
    return identity


def start_attempt(out, identity, phase):
    write_receipt(
        out,
        "attempt",
        {
            "id": uuid4().hex,
            "schema": SCHEMA,
            "source": "synthetic",
            "code": identity,
            "phase": phase,
        },
    )


def _is_sha256(value):
    return isinstance(value, str) and fullmatch(r"[a-f0-9]{64}", value) is not None


def _check_file(path, expected):
    if not _is_sha256(expected) or checksum(path) != expected:
        raise ValueError(f"SHA-256 заморозки J2 расходится: {path.name}")


def _check_pins(out, identity, expected):
    if (
        not isinstance(expected, dict)
        or expected.get("schema") != SCHEMA
        or expected.get("code") != identity
    ):
        raise ValueError("Заморозка относится к другому коду или формату J2")
    hashes = expected.get("files_sha256")
    if not isinstance(hashes, dict) or set(hashes) != set(FILES):
        raise ValueError("Неполный комплект файлов заморозки J2")
    _check_file(out / "attempt.json", expected.get("attempt_sha256"))
    for name in FILES:
        _check_file(out / name, hashes[name])


def check_journal(out, expected, *, required=False):
    journal = out / JOURNAL
    if required or journal.exists():
        _check_file(journal, expected)


def binding(out, identity):
    from .selection import CANONICAL_VERSION

    base = a2.binding(out, identity)
    attempt = read_json(out / "attempt.json")
    if (
        attempt.get("schema") != SCHEMA
        or attempt.get("source") != "synthetic"
        or not isinstance(attempt["id"], str)
        or fullmatch(r"[a-f0-9]{32}", attempt["id"]) is None
    ):
        raise ValueError("Попытка не относится к искусственной заморозке J2")
    selection = read_json(out / "second-decision.json")["selection"]
    fingerprint = selection.get("canonical_sha256")
    rows = selection.get("canonical_rows")
    version = selection.get("canonical_version")
    if (
        selection.get("complete") is not True
        or selection.get("status") not in {"selected", "no_robust_candidate"}
        or not _is_sha256(fingerprint)
        or type(rows) is not int
        or rows < 0
        or rows != selection.get("enumerated_vectors")
        or version != CANONICAL_VERSION
    ):
        raise ValueError("Нет завершенного канонического перечня J2")
    check_journal(out, fingerprint)
    return {
        **base,
        "schema": SCHEMA,
        "attempt_id": attempt["id"],
        "candidate_sha256": fingerprint,
        "canonical_rows": rows,
        "canonical_version": version,
    }


def sealed(out, identity):
    result_path = out / "result.json"
    result_sha256 = checksum(result_path)
    result = read_json(result_path)
    expected = result.get("handoff")
    if result.get("status") != AWAITING_REVIEW:
        raise ValueError("Нет полной заморозки J2")
    _check_pins(out, identity, expected)
    actual = binding(out, identity)
    if actual != expected or checksum(result_path) != result_sha256:
        raise ValueError("Изменился пакет заморозки J2")
    return {**actual, "result_sha256": result_sha256}


def review_receipt(bound):
    return {"kind": REVIEW_KIND, "status": "passed", "binding": bound}


def require_review(frozen, receipt_path, identity):
    receipt = read_json(receipt_path)
    if receipt.get("kind") != REVIEW_KIND or receipt.get("status") != "passed":
        raise ValueError("Требуется внешняя квитанция пересчета J2")
    expected = receipt.get("binding")
    _check_pins(frozen, identity, expected)
    _check_file(frozen / "result.json", expected.get("result_sha256"))
    actual = sealed(frozen, identity)
    if receipt != review_receipt(actual):
        raise ValueError("Внешняя квитанция J2 относится к другому пакету или коду")
    return actual


def verify_replayed_files(out, expected):
    a2.verify_replayed_files(out, expected)
    check_journal(out, expected["candidate_sha256"], required=True)
