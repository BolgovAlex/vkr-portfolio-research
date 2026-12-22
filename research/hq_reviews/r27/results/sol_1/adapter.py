"""Подготовить вход Markowitz R22 или проверить готовое свидетельство"""

import csv
from dataclasses import dataclass
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
MANIFEST_SHA = "b66c4adc0508bee73a952c20a8e61f13b0b68e407a7683c47008b323a5a0f27f"
CATALOG = "research/hq_reviews/r26/results/astra"
R22 = "research/hq_reviews/r22/results/sol_1"
SHORT = ("2019-12-31", "2020-01-31")
STATE_FILES = ("state.csv", "holdings.csv", "marks.csv")
FILES = {*STATE_FILES, "forecast.json"}
MODES = ("separate", "once")
TARGET_FIELDS = ("model", "signal", "security_id", "rule_status", "target_shares")


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        self.status = status
        self.key = tuple(key)
        super().__init__(reason)


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


@dataclass(frozen=True)
class PinnedPacket:
    packet: object
    inventory: bytes
    inventory_sha256: str


@dataclass(frozen=True)
class Launch:
    command: tuple[str, ...]
    cwd: Path
    output: Path
    python: str
    dependencies: tuple[str, ...]
    input_sha256: dict
    positions: int
    cases: tuple[str, ...]
    matrix_sha256: dict
    execution: str


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = (HERE / "manifest.json").read_bytes()
        require(digest(raw) == MANIFEST_SHA, ("manifest.json",), "изменен манифест роли")
        self.spec = json.loads(raw)

    def read(self, rel):
        path = self.root / rel
        expected = self.spec["sha256"].get(rel)
        require(expected is not None, (rel,), "файл вне описи роли")
        require(path.is_file(), (rel,), "нет закрепленного файла", "UNKNOWN")
        require(not path.is_symlink(), (rel,), "вместо файла передана ссылка")
        raw = path.read_bytes()
        require(digest(raw) == expected, (rel,), "SHA-256 отличается от закрепленного")
        return raw

    def module(self, rel, label):
        raw = self.read(rel)
        path = self.root / rel
        name = f"_r27_{label}_{digest(str(self.root).encode())[:12]}"
        if name not in sys.modules:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            try:
                exec(compile(raw, str(path), "exec"), module.__dict__)
            except BaseException:
                del sys.modules[name]
                raise
        return sys.modules[name]

    def catalog(self):
        self.read(f"{CATALOG}/inputs.json")
        return self.module(f"{CATALOG}/intake.py", "catalog").Catalog(self.root)


def bound(sources, value):
    pin = value if isinstance(value, PinnedPacket) else None
    packet = pin.packet if pin is not None else value
    key = getattr(packet, "model", ""), getattr(packet, "signal", "")
    require(key[0] == "M", key, "ожидается пакет M")
    try:
        catalog = sources.catalog()
        require(key[1] in catalog.calendar, key, "сигнал вне календаря")
        require(set(packet.files) == FILES and set(packet.matrices) == set(MODES),
                key, "неполный или лишний набор файлов")
        forecast = catalog.forecast(*key)
        if key[1] in SHORT:
            trusted = catalog.nominal(forecast)
        else:
            require(pin is not None, key, "нет отдельно закрепленной полной описи", "UNKNOWN")
            require(digest(pin.inventory) == pin.inventory_sha256, key, "SHA-256 независимой описи изменен")
            inventory = json.loads(pin.inventory)
            require(isinstance(inventory, dict), key, "неверный формат описи")
            trusted = catalog.bind(forecast, {name: packet.files[name] for name in STATE_FILES}, inventory)
        require(packet.lock == trusted.lock, key, "опись пакета отличается от закрепленной")
        require(packet.files == trusted.files, key, "байты входов отличаются от закрепленных")
        require(packet.matrices == trusted.matrices, key, "матрицы отличаются от закрепленных")
        return trusted
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, csv.Error) as err:
        reason = err.strerror if isinstance(err, OSError) else str(err)
        raise Refusal(getattr(err, "status", "STOP"), key, reason) from None


def stage(sources, packet, work, *, for_search=False, evidence=None):
    work = Path(work).resolve()
    key = packet.model, packet.signal
    require(not work.exists(), key, "изолированный каталог уже существует")
    work.mkdir(parents=True)
    paths = [*sources.spec["groups"]["markowitz_check"], f"{CATALOG}/consumer.py"]
    if for_search:
        paths.extend(sources.spec["groups"]["markowitz_future_search"])
    files = {path: sources.read(path) for path in paths}
    files.update({f"input/{name}": raw for name, raw in packet.files.items()})
    files["worker.py"] = (HERE / "worker.py").read_bytes()
    if evidence is not None:
        files["certificates.json"] = evidence
    seal = encode({"packet": json.loads(packet.lock), "files": {p:digest(raw) for p,raw in files.items()},
                   "search": for_search})
    for path, data in files.items():
        file = work / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    (work / "seal.json").write_bytes(seal)
    return work, digest(seal)


def invoke(work, seal, action, key):
    cmd = (sys.executable, "-I", "-S", "-B", str(work / "worker.py"), action, seal)
    proc = subprocess.run(cmd, cwd=work, capture_output=True, check=False)
    try:
        reply = json.loads(proc.stdout)
    except (ValueError, UnicodeError):
        raise Refusal("STOP", key, "проверка R22 завершилась без квитанции") from None
    if proc.returncode:
        raise Refusal(reply["status"], reply.get("key") or key, reply["reason"])
    require(reply["status"] == "PASS", key, "противоречивая квитанция R22")
    return reply


def prepare(root, packet, work):
    """Вернуть точную команду и зависимости будущего запуска после приема пакета"""
    sources = Sources(root)
    accepted = bound(sources, packet)
    key = accepted.model, accepted.signal
    workspace, seal = stage(sources, accepted, work, for_search=True)
    checked = invoke(workspace, seal, "check", key)
    env = sources.spec["future_search_environment"]
    return Launch(
        (sys.executable, "-I", "-B", str(workspace / "worker.py"), "search", seal),
        workspace, workspace / "result", env["python"], tuple(env["dependencies"]),
        json.loads(accepted.lock)["hashes"], checked["positions"], tuple(checked["cases"]),
        checked["matrices"], checked["execution"],
    )


def verify(root, packet, evidence, out):
    """Проверить certificates.json и записать вычисленные цели без входной таблицы целей"""
    sources = Sources(root)
    accepted = bound(sources, packet)
    key = accepted.model, accepted.signal
    require(evidence is not None, key, "нет certificates.json", "UNKNOWN")
    ref = Path(evidence)
    if ref.is_dir():
        ref /= "certificates.json"
    require(ref.is_file(), key, "нет certificates.json", "UNKNOWN")
    require(not ref.is_symlink(), key, "свидетельство передано ссылкой")
    with TemporaryDirectory(prefix="r27-sol1-proof-") as directory:
        workspace, seal = stage(sources, accepted, Path(directory) / "check", evidence=ref.read_bytes())
        checked = invoke(workspace, seal, "verify", key)
    out = Path(out)
    require(not out.exists(), key, "каталог целей уже существует")
    out.mkdir(parents=True)
    rows = checked.pop("targets")
    with (out / "targets.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(TARGET_FIELDS)
        writer.writerows(rows)
    return checked
