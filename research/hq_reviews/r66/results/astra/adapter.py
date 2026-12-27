"""R66. Подготовка одной задачи Келли и проверка ее свидетельств"""
import importlib.util
import hashlib
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent
NEXT = {
    "2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03", "2020-02-28": "2020-03-02",
    "2020-03-31": "2020-04-01", "2020-04-30": "2020-05-01", "2020-05-29": "2020-06-01",
    "2020-06-30": "2020-07-01", "2020-07-31": "2020-08-03", "2020-08-31": "2020-09-01",
    "2020-09-30": "2020-10-01", "2020-10-30": "2020-11-02", "2020-11-30": "2020-12-01",
}


def package():
    # Отдельное пространство имен без замены общих модулей штаба
    expected = {p: h for h, p in (line.split() for line in (HERE/"program.sha256").read_text().splitlines())}
    for leaf in ("__init__", "common", "geometry", "scenarios", "task", "proof", "verify"):
        filename = f"kelly/{leaf}.py"
        path = HERE / filename
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected.get(filename):
            raise ImportError(filename)
    name = "_r66_astra_" + str(id(NEXT))
    spec = importlib.util.spec_from_file_location(name, HERE / "kelly/__init__.py",
                                                  submodule_search_locations=[str(HERE / "kelly")])
    if spec is None or spec.loader is None:
        raise ImportError("R66 Astra")
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[name] = pkg
    spec.loader.exec_module(pkg)
    importlib.import_module(name + ".verify")
    return pkg


kernel = package()


def check_program(files):
    """Опись кода этой версии хранится отдельно от плана конкретной задачи"""
    key = ("program.sha256",)
    lines = (HERE / key[0]).read_text(encoding="utf-8").splitlines()
    expected = {name: sha for sha, name in (line.split() for line in lines)}
    names = (*kernel.task.PROGRAM, "adapter.py", "kelly/verify.py")
    kernel.common.require(len(lines) == len(names) and set(expected) == set(names), key, "program list")
    for name in names:
        raw = files[name] if name in files else (HERE / name).read_bytes()
        kernel.common.require(kernel.common.digest(raw) == expected[name], (name,), "program hash")


def process(request, work) -> dict:
    key = ("request",)
    common = kernel.common
    try:
        common.require(type(request) is dict and isinstance(work, Path), key, "request or work")
        common.same_keys(key, request, kernel.task.REQUEST, "field", "UNKNOWN")
        model, signal = request["model"], request["date"]
        common.require(type(model) is str and model in common.MODELS, ("model",), "expected H or B")
        common.require(type(signal) is str and signal in NEXT, (model, "date"), "outside schedule")
        key = (model, signal)
        task, files = kernel.task.layout(HERE, request, NEXT[signal])
        check_program(files)
        if request["op"] == "verify":
            return kernel.verify.verify(work, task, files)
        common.require(not work.exists() and not work.is_symlink(), key+("work",), "already exists")
        work.mkdir(parents=True)
        for name, value in files.items():
            dest = work / name
            dest.parent.mkdir(exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(value)
        hashes = {k: common.digest(v) for k, v in files.items()}
        pin = hashes["plan.json"]
        loaded = kernel.task.read_task(work, pin)
        common.require(loaded == task, key, "staged input mismatch")
        return dict(status="OK", cwd=".", argv=["-I", "-B", "-S", "solve.py", pin], files=hashes)
    except common.Reject as err:
        detail = err.body
        status, where, reason = detail["status"], detail["key"], detail["reason"]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError) as err:
        status, where, reason = "STOP", key, type(err).__name__
        if isinstance(err, KeyError):
            where = (*key, str(err.args[0]))
    return dict(status=status, issues=[dict(key="/".join(map(str, where)) or "request", reason=reason)])
