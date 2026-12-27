"""R83. Изолированные учебные stage и verify из принятой версии R82"""

from hashlib import sha256
from importlib import util
from pathlib import Path

BASE = Path(__file__).resolve().parents[3]/"r82/results/astra"
ADAPTER = "a0938c236dca4c799724996d855fb9a299e7013a271555f919fa834bce7f1e9d"
MANIFEST = "c377cb8e0c141ca0e68731efbd47e0904a5d4751e6caff5f599a6a22a8390bc2"


def _load():
    path = BASE/"adapter.py"
    if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != ADAPTER:
        raise ImportError("R82 adapter")
    spec = util.spec_from_file_location("_r83_astra_r82", path)
    if spec is None or spec.loader is None:
        raise ImportError("R82")
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_r82 = _load()


def _unexecuted(request, work, answer):
    """До появления свидетельства отличаем чужой готовый план от своего"""
    if not work.is_dir() or not any(work.iterdir()):
        return answer
    old = _r82.program()
    kernel = old.kernel
    key = "/".join(request[k] for k in ("year", "signal", "model"))
    try:
        # Этот путь доступен только после успешной проверки запроса средствами R82
        req, window = _r82.translate(request, kernel)
        task, files = _r82.prepare(old, req, window)
        expected = sha256(files["plan.json"]).hexdigest()
        loaded = kernel.task.read_task(work, expected)
        if loaded != task:
            return dict(status="STOP", issues=[dict(key=key, reason="stage changed")])
        return answer
    except kernel.common.Reject as exc:
        suffix = "/".join(map(str, exc.body["key"]))
        return dict(status="STOP", issues=[dict(key=key+"/"+suffix, reason=exc.body["reason"])])


def process(request, work=None) -> dict:
    if type(request) is not dict or request.get("synthetic") is not True:
        return dict(status="STOP", issues=[dict(key="synthetic", reason="SYNTHETIC only")])
    try:
        if sha256((BASE/"program.sha256").read_bytes()).hexdigest() != MANIFEST:
            return dict(status="STOP", issues=[dict(key="program.sha256", reason="R82 manifest")])
        result = _r82.process(request, work)
        if (request.get("op") == "verify" and result["status"] == "STOP"
                and result["issues"][0]["reason"] == "NO_EXECUTION"):
            return _unexecuted(request, work, result)
        return result
    except OSError:
        return dict(status="STOP", issues=[dict(key="work", reason="unavailable source or stage")])
    except (ValueError, KeyError, TypeError, ImportError, ArithmeticError, IndexError, AttributeError) as err:
        return dict(status="STOP", issues=[dict(key="work", reason=type(err).__name__)])
