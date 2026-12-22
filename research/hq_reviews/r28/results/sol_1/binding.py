"""Связать выход учета Sol 2 с фиксированным прогнозом и описью"""

import csv
from fractions import Fraction
from hashlib import sha256
import importlib
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
MANIFEST_SHA = "df4d8e32ece9b278342bfdcff34de3ca6a7254bb2874fab0e1a82db07aa67695"
R25 = Path("research/hq_reviews/r25")
R26 = "research/hq_reviews/r26"
R27 = "research/hq_reviews/r27"
INTAKE = f"{R26}/results/astra/intake.py"
DECISION = f"{R26}/results/sol_1/decision.py"
ADAPTER = f"{R27}/results/sol_1/adapter.py"
SHORT = ("2019-12-31", "2020-01-31")
MODELS = ("H", "B", "M")
STATE_KEY = ("model", "signal")
POSITION_KEY = (*STATE_KEY, "security_id")
MARK_KEY = ("signal", "security_id")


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


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = (HERE / "manifest.json").read_bytes()
        require(digest(raw) == MANIFEST_SHA, ("manifest.json",), "изменен замороженный манифест")
        self.spec = json.loads(raw)

    def read(self, rel):
        rel = str(rel)
        file = self.root / rel
        expected = self.spec["sha256"].get(rel)
        require(expected is not None, (rel,), "файл вне описи роли")
        require(file.is_file(), (rel,), "нет закрепленного файла", "UNKNOWN")
        require(not file.is_symlink(), (rel,), "вместо файла передана ссылка")
        raw = file.read_bytes()
        require(digest(raw) == expected, (rel,), "SHA-256 отличается от закрепленного")
        return raw

    def module(self, rel, *, local_imports=False):
        raw = self.read(rel)
        path = self.root / rel
        parts = Path(rel).with_suffix("").parts
        before = sys.path[:]
        try:
            sys.path.insert(0, str(self.root))
            if local_imports:
                sys.path.insert(0, str(path.parent))
            module = importlib.import_module(".".join(parts))
        finally:
            sys.path[:] = before
        require(Path(module.__file__).resolve().read_bytes() == raw, (rel,), "загружена другая версия модуля")
        return module

    def catalog(self):
        raw = self.read(f"{R26}/results/astra/inputs.json")
        intake = self.module(INTAKE)
        require(Path(intake.__file__).with_name("inputs.json").read_bytes() == raw,
                (INTAKE,), "загружена другая опись Catalog")
        return intake, intake.Catalog(self.root)

    def adapter(self):
        raw = self.read(f"{R27}/results/sol_1/manifest.json")
        adapter = self.module(ADAPTER)
        require(Path(adapter.__file__).with_name("manifest.json").read_bytes() == raw,
                (ADAPTER,), "загружена другая опись R27 Sol 1")
        return adapter


def csv_rows(raw):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    header = reader.fieldnames or []
    require(header and len(header) == len(set(header)), ("csv",), "пустой заголовок или повтор поля")
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), ("csv",), "неполная строка CSV")
    return rows


def index(rows, columns, context=()):
    result = {}
    for row in rows:
        key = tuple(row.get(col) for col in columns)
        require(all(key) and key not in result, key if all(key) else context, "пустой или повторный ключ")
        result[key] = row
    return result


def compare(actual, reference, columns, numeric=(), *, ordered=False, missing="STOP"):
    left, right = index(actual, columns), index(reference, columns)
    if left.keys() != right.keys():
        key = min(left.keys() ^ right.keys())
        raise Refusal(missing if key not in left else "STOP", key, "состав ключей отличается от ожидаемого")
    if ordered:
        for observed, expected in zip(left, right, strict=True):
            require(observed == expected, observed, "порядок строк отличается от порядка входа")
    for key, row in left.items():
        other = right[key]
        require(row.keys() == other.keys(), key, "поля строки отличаются от ожидаемых")
        for field in row:
            a, b = row[field], other[field]
            if field in numeric:
                require(a is not None and a != "", key, f"неизвестно {field}", "UNKNOWN")
                require(not isinstance(a, (float, bool)) and not isinstance(b, (float, bool)),
                        key, f"{field} требует точной записи")
                equal = Fraction(a) == Fraction(b)
            else:
                equal = a == b
            require(equal, key, f"{field} отличается от ожидаемого значения")


def window_inputs(catalog, signal):
    window = next(row for row in catalog.csv(R25 / "inputs/windows.csv") if row["signal"] == signal)
    universe = tuple(row for row in catalog.csv(R25 / "inputs/universe.csv") if row["signal"] == signal)
    marks = tuple(row for row in catalog.csv(R25 / "results/sol_1/output/marks.csv") if row["signal"] == signal)
    return dict(window=window, universe=universe, marks=marks)


def serialize(intake, decision):
    return {
        "state.csv": intake.table((decision.state,), intake.STATE),
        "holdings.csv": intake.table(decision.holdings, intake.HELD),
        "marks.csv": intake.table(decision.marks, intake.MARKS),
    }


def check_decision(sources, catalog, decision, key):
    module = sources.module(DECISION)
    holdings = index(decision.holdings, POSITION_KEY, key)
    quotes = index(decision.marks, MARK_KEY, key)
    for signal, sid in quotes:
        require((*key, sid) in holdings and signal == key[1], (*key, sid), "для отметки отсутствует позиция")
    expected = module.prepare(
        decision.state, decision.holdings, inventory_complete=True, inventory_as_of_utc=key[1]+"T23:00:00+00:00",
        **window_inputs(catalog, key[1]),
    )
    require(decision.state.keys() == expected.state.keys(), key, "лишнее или пропущенное поле состояния")
    compare(decision.holdings, expected.holdings, POSITION_KEY, ("held_shares", "mark_usd"), ordered=True)
    compare(decision.marks, expected.marks, MARK_KEY, ("mark_usd",), ordered=True, missing="UNKNOWN")


def archive_inventory(sources, intake, packet):
    model, signal = packet.model, packet.signal
    pins = json.loads(packet.lock)["hashes"]
    raw = intake.encode(dict(model=model, signal=signal, complete=True, hashes=pins))
    expected = sources.spec["archived_inventory_sha256"][f"{model}_{signal}"]
    require(digest(raw) == expected, (model, signal), "архивная опись отличается от независимо закрепленной")
    return raw, expected


def compare_archive(decision, packet):
    archive = packet.files
    key = packet.model, packet.signal
    compare((decision.state,), csv_rows(archive["state.csv"]), STATE_KEY,
            ("nav_usd", "settled_usd", "unsettled_usd", "rights_usd"))
    compare(decision.holdings, csv_rows(archive["holdings.csv"]), POSITION_KEY, ("held_shares", "mark_usd"))
    wanted = {row["security_id"] for row in decision.holdings}
    execution = json.loads(packet.lock)["execution"]
    marks = []
    for row in csv_rows(archive["marks.csv"]):
        sid = row["security_id"]
        if sid not in wanted:
            require(row["active"] == "0", (*key, sid), "архивный активный выпуск не вошел во вход")
            continue
        if "next_session" not in row:
            require(key[0] == "M" and row["signal"] == key[1], (*key, sid), "неверный срез старых отметок")
            row["next_session"] = execution
        marks.append(row)
    compare(decision.marks, marks, MARK_KEY, ("mark_usd",))


def bind_decision(root, decision, inventory, inventory_sha256):
    """Вернуть общий PinnedPacket, опираясь на доверенный хеш отдельно от решения"""
    key = ()
    try:
        key = decision.state.get("model"), decision.state.get("signal")
        require(key[0] in MODELS, key, "неизвестная книга")
        require(inventory is not None and inventory_sha256, key, "нет независимой описи", "UNKNOWN")
        require(digest(inventory) == inventory_sha256, key, "SHA-256 независимой описи изменен")
        declared = json.loads(inventory)
        require(isinstance(declared, dict), key, "неверная форма описи")
        require((declared.get("model"), declared.get("signal")) == key, key, "опись другой книги или даты")
        require(declared.get("complete") is True, key, "полнота описи не подтверждена", "UNKNOWN")
        sources = Sources(root)
        intake, catalog = sources.catalog()
        require(key[1] in catalog.calendar, key, "дата вне подготовленных окон")
        forecast = catalog.forecast(*key)
        pins = declared.get("hashes")
        require(isinstance(pins, dict), key, "нет хешей ожидаемых файлов", "UNKNOWN")
        require(pins.get("forecast.json") == digest(forecast.files["forecast.json"]),
                key, "хеш прогноза отличается от фиксированного")
        check_decision(sources, catalog, decision, key)
        files = serialize(intake, decision)
        hashes = {name:digest(raw) for name,raw in {**forecast.files, **files}.items()}
        packet_type = sources.adapter().PinnedPacket
        if key[1] not in SHORT:
            require(pins == hashes, key, "файлы отличаются от независимо закрепленной описи")
            return packet_type(catalog.bind(forecast, files, declared), inventory, inventory_sha256)
        archive = catalog.nominal(forecast)
        compare_archive(decision, archive)
        archived_hashes = json.loads(archive.lock)["hashes"]
        if pins == archived_hashes:
            return packet_type(archive, inventory, inventory_sha256)
        require(pins == hashes, key, "файлы отличаются от независимо закрепленной описи")
        raw, expected = archive_inventory(sources, intake, archive)
        return packet_type(archive, raw, expected)
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error, StopIteration) as err:
        reason = err.strerror if isinstance(err, OSError) else str(err)
        raise Refusal(getattr(err, "status", "STOP"), getattr(err, "key", key), reason) from None
