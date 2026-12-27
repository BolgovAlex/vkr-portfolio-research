"""Интерфейс условного закрытия для контрольных счетов E и C"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


PRACTICE = Path(__file__).resolve().parents[2] / "practice.py"
REQUEST_FIELDS = frozenset({
    "op", "model", "signal", "date", "days", "account", "orders", "closes", "execution", "settlement",
})
MODELS = ("E", "C")


def load_practice():
    spec = spec_from_file_location("r64_sol4_practice", PRACTICE)
    if spec is None or spec.loader is None:
        raise ImportError(str(PRACTICE))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


practice = load_practice()
close_kernel = practice.kernel("sol_4")


def process(request):
    """Проверяет границу вызова и передает цены одного закрытия из входного запроса"""
    if not isinstance(request, dict):
        return {"status": "STOP", "issues": [{"key": "request", "reason": "EXPECTED_OBJECT"}]}
    missing = REQUEST_FIELDS - request.keys()
    unexpected = request.keys() - REQUEST_FIELDS
    if unexpected:
        return {"status": "STOP", "issues": [{"key": str(key), "reason": "UNEXPECTED_FIELD"}
                                             for key in sorted(unexpected, key=str)]}
    if missing:
        return {"status": "UNKNOWN", "issues": [{"key": key, "reason": "MISSING_FIELD"} for key in sorted(missing)]}
    if request["op"] != "close" or request["model"] not in MODELS:
        if request["op"] != "close":
            issue = {"key": "op", "reason": "EXPECTED_CLOSE"}
        else:
            issue = {"key": "model", "reason": "EXPECTED_E_OR_C"}
        return {"status": "STOP", "issues": [issue]}
    return close_kernel(request)
