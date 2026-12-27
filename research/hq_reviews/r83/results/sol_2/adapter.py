"""Изолированное подключение принятого дневного счета R82."""

from functools import lru_cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


LEGACY = "research/hq_reviews/r82/results/sol_2/adapter.py"
LEGACY_SHA = "e32766dc3ba8ce48c67fe533bf32bfa28b9524d5d03bb4703daba8f7534469d4"
SYNTHETIC_IDS = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))


@lru_cache(maxsize=1)
def _load():
    path = Path(__file__).resolve().parents[5] / LEGACY
    if sha256(path.read_bytes()).hexdigest() != LEGACY_SHA:
        raise ValueError("SHA-256 принятого дневного адаптера не совпадает")
    spec = spec_from_file_location("_r83_sol2_accepted_r82", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _codes(request):
    for scope, maps, rows in (
        ("account", ("stock", "marks_cents"), ("unsettled", "rights", "paid_at_close")),
        ("actions", (), ("earned", "paid", "rights")),
        ("close", ("prices_cents",), ("fills",)),
    ):
        component = request.get(scope)
        if not isinstance(component, dict):
            continue
        for field in maps:
            values = component.get(field)
            if isinstance(values, dict):
                for code in values:
                    yield code, f"{scope}/{field}"
        for field in rows:
            values = component.get(field)
            if isinstance(values, list):
                for item in values:
                    if isinstance(item, dict) and "security_id" in item:
                        yield item["security_id"], f"{scope}/{field}"
    orders = request.get("orders")
    if isinstance(orders, list):
        for item in orders:
            if isinstance(item, dict) and "security_id" in item:
                yield item["security_id"], "orders"


def _stop(key, reason):
    return {"status": "STOP", "issues": [{"key": key, "reason": reason}]}


def process(request, work=None):
    if not isinstance(request, dict) or request.get("op") != "day":
        return _stop("op", "Ожидается day")
    if request.get("synthetic") is not True:
        return _stop("synthetic", "Дневной счет разрешен только на искусственном входе")
    for code, key in _codes(request):
        if not isinstance(code, str) or code not in SYNTHETIC_IDS:
            return _stop(key + "/security_id", "Код выпуска вне вымышленных примеров R82")
    try:
        legacy = _load()
    except (OSError, ValueError, ImportError):
        return _stop("adapter/source", "Проверенный исходник R82 недоступен или не совпадает по SHA-256")
    return legacy.process(request, work=work)
