"""R82. Два старта, статический срез и учебный вход Келли без вызова решателя"""

import csv
from copy import deepcopy
from fractions import Fraction
from functools import cache
import hashlib
import importlib.util
import io
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
OLD = "research/hq_reviews/r66/results/astra"
R81 = "research/hq_reviews/r81"
R82 = "research/hq_reviews/r82"
CALENDAR = R82+"/shared/calendar.csv"
SCHEDULE = R82+"/shared/schedule.csv"
INVENTORY = "8322a8c41ae625f507a63a7de42d147dfdbde515247a90d40ba2352d20054a11"
YEARS = ("2019", "2021")
METHODS = {"H": "history", "B": "boosted_market"}


class Invalid(ValueError):
    def __init__(self, key, reason):
        self.key = key
        super().__init__(reason)


def check(test, key, reason):
    if not test:
        raise Invalid(key, reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def inventory():
    data = (HERE/"inputs.sha256").read_bytes()
    check(digest(data) == INVENTORY, "inputs.sha256", "inventory changed")
    return {name: h for h, name in (line.split("  ", 1) for line in data.decode().splitlines())}


def checked(root, path, expected):
    src = root/path
    check(src.is_file() and not src.is_symlink() and src.resolve() == root.resolve()/path,
          path, "missing or linked source")
    raw = src.read_bytes()
    check(digest(raw) == expected, path, "SHA-256 mismatch")
    return raw


@cache
def _import_adapter(root):
    # В проверенной версии R66 загрузка ограничена подготовкой и проверкой
    path = root/OLD/"adapter.py"
    spec = importlib.util.spec_from_file_location("_r82_source_r66", path)
    if spec is None or spec.loader is None:
        raise ImportError("R66")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def program(root=ROOT):
    pins = inventory()
    # Новая граница вызова проверяется отдельно от неизменной программы R66
    boundary = (HERE/"program.sha256").read_text(encoding="utf-8").splitlines()
    check(boundary == [digest((HERE/name).read_bytes())+"  "+name
                       for name in ("adapter.py", "inputs.sha256", "synthetic.sha256", "forecast.sha256")],
          "program.sha256", "adapter hash")
    for name, sha in pins.items():
        if name.startswith(OLD+"/"):
            checked(root, name, sha)
    old = _import_adapter(root)
    old.check_program({})
    return old


def schedule(root=ROOT):
    pins = inventory()

    def rows(name):
        return list(csv.DictReader(io.StringIO(checked(root, name, pins[name]).decode("utf-8"))))

    calendar, windows = rows(CALENDAR), rows(SCHEDULE)
    result = {}
    for year in YEARS:
        days = [r for r in calendar if r["year"] == year and r["trading"] == "1"]
        sessions = [r["date"] for r in days]
        signals = [r["date"] for r in days if r["signal"] == "1"]
        slots = [r for r in windows if r["year"] == year]
        check(len(sessions) == 253 and sessions == sorted(set(sessions)) and len(signals) == 12
              and signals[0] == sessions[0] == f"{int(year)-1}-12-31"
              and [r["signal"] for r in slots] == signals, year, "start or calendar")
        for i, row in enumerate(slots):
            key = year, signals[i]
            last = signals[i+1] if i < 11 else sessions[-1]
            check(row["next_session"] == sessions[sessions.index(signals[i])+1]
                  and row["end"] == last and int(row["slot"]) == i+1, "/".join(key), "window")
            result[key] = row
    check(len(result) == len(windows) == 24, "schedule", "signal count")
    return result


def bound(name, key, value, kernel):
    """Хеш одного документа включает коды и порядок, отсутствующие в хеше 960 чисел"""
    lines = (HERE/name).read_text(encoding="utf-8").splitlines()
    pins = {k: sha for sha, k in (line.split("  ", 1) for line in lines)}
    check(len(pins) == len(lines) and pins.get(key) == digest(kernel.common.encode(value)),
          key, "dated document mismatch")


def forecast_at(year, signal, model, records=None, root=ROOT):
    """Только статическая выдача одной книги. Для проверки усечения records индексируется по сигналу"""
    check(year in YEARS and model in METHODS and (year, signal) in schedule(root), "forecast", "key")
    kernel = program(root).kernel
    if records is None:
        source = R81+f"/shared/signals_{year}.json"
        checked(root, source, inventory()[source])
        records = kernel.common.read_json(root/source)
    method = METHODS[model]
    key = "/".join((year, signal, model))
    check(signal in records and method in records[signal], key, "missing forecast")
    item = deepcopy(records[signal][method])
    bound("forecast.sha256", key, item, kernel)
    kernel.task.forecast((model, signal), item["forecast"], item["matrix_sha256"])
    return item


def teaching_document(template, active, signal, model):
    doc = deepcopy(template)
    method = METHODS[model]
    doc.update(ids=list(active), signal=signal, forecasts={method: doc["forecasts"][method]})
    return doc


def translate(request, kernel):
    common = kernel.common
    fields = (*kernel.task.REQUEST, "year", "signal", "synthetic")
    common.same_keys(("request",), request, fields, "field", "UNKNOWN")
    model, year, signal = (request[f] for f in ("model", "year", "signal"))
    key = model, year, signal
    common.require(all(type(v) is str for v in key) and model in common.MODELS and year in YEARS,
                   ("request",), "model or year")
    common.require(request["synthetic"] is True, key, "SYNTHETIC only")
    common.require(request["date"] == signal, key, "decision date")
    windows = schedule()
    common.require((year, signal) in windows, key, "outside schedule")
    bound("synthetic.sha256", "/".join((year, signal, model)), request["forecast"], kernel)
    return {k: request[k] for k in kernel.task.REQUEST}, windows[year, signal]


def prepare(old, req, window):
    """Проверка описи, порядка столбцов, остатков и начала одинакова для stage и verify"""
    kernel = old.kernel
    task, files = kernel.task.layout(old.HERE, req, window["next_session"])
    old.check_program(files)
    expected = task.ids+sorted(set(task.positions)-set(task.ids))
    for label in ("quotes", "holdings"):
        check([r["security_id"] for r in req[label]] == expected, label, "issue order")
    # Разрешены только вымышленные отметки и коды этого окна, в том числе выбывшие
    marks = {code: int(p*100) for code, (_, p) in task.positions.items()}
    bound("synthetic.sha256", f"{window['year']}/{window['signal']}/marks/{len(marks)}", marks, kernel)
    if window["slot"] == "1":
        bal = req["state"]
        values = tuple(Fraction(bal[k]) for k in kernel.common.STATE[2:])
        check(values == (100000, 100000, 0, 0) and all(n == 0 for n, p in task.positions.values()),
              "state", "initial balance")
    return task, files


def stage(work, task, files, kernel):
    # Собираем во временной папке и передаем только после повторного разбора плана
    check(not work.exists() and work.parent.is_dir() and not any(work.parent.iterdir()),
          "work", "expected new path inside empty directory")
    hashes = {name: digest(raw) for name, raw in files.items()}
    pin = hashes["plan.json"]
    with TemporaryDirectory(dir=work.parent) as temp:
        folder = Path(temp)/"stage"
        for name, raw in files.items():
            dest = folder/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(raw)
        loaded = kernel.task.read_task(folder, pin)
        check(loaded == task, "plan.json", "staged input mismatch")
        folder.replace(work)
    return dict(status="OK", cwd=".", argv=["-I", "-B", "-S", "solve.py", pin], files=hashes)


def process(request, work=None) -> dict:
    key = "request"
    try:
        check(type(request) is dict, key, "object expected")
        check(isinstance(work, Path) and not work.is_symlink(), "work", "workspace path")
        old = program()
        kernel = old.kernel
        try:
            req, window = translate(request, kernel)
            key = "/".join((request["model"], request["year"], request["signal"]))
            task, files = prepare(old, req, window)
            if req["op"] == "verify":
                return kernel.verify.verify(work, task, files)
            return stage(work, task, files, kernel)
        except kernel.common.Reject as exc:
            body = exc.body
            where = "/".join(map(str, body["key"])) or key
            return dict(status=body["status"], issues=[dict(key=where, reason=body["reason"])])
    except Invalid as exc:
        where = key+"/"+exc.key if exc.key != key else key
        reason = str(exc)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError, ImportError) as exc:
        where, reason = key, type(exc).__name__
    return dict(status="STOP", issues=[dict(key=where, reason=reason)])
