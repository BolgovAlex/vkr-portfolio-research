"""Операция close на вымышленных выпусках из примеров R82"""

import importlib.util
from pathlib import Path


SYNTHETIC_IDS = frozenset(f"CUSIP.ZZ{number:07d}" for number in range(1, 18))


def _load_close():
    path = Path(__file__).resolve().parents[3] / "r82/results/sol_4/adapter.py"
    spec = importlib.util.spec_from_file_location("r82_sol4_close", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Не загружен модуль close из {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.process


_process_close = _load_close()


def _keys(request):
    account = request.get("account")
    if isinstance(account, dict):
        for field in ("stock", "marks_cents"):
            entries = account.get(field)
            if isinstance(entries, dict):
                for issue in entries:
                    yield f"account/{field}", issue
        queues = [(f"account/{field}", account.get(field))
                  for field in ("unsettled", "rights", "paid_at_close")]
    else:
        queues = []
    prices = request.get("prices_cents")
    if isinstance(prices, dict):
        for issue in prices:
            yield "prices_cents", issue
    for field, rows in [("orders", request.get("orders")), *queues]:
        if isinstance(rows, list):
            for index, row in enumerate(rows):
                if isinstance(row, dict) and "security_id" in row:
                    yield f"{field}/{index}/security_id", row["security_id"]


def process(request, work=None):
    """Сохраняет операцию и ответ R82, проверяя допуск кодов R83"""
    if isinstance(request, dict) and request.get("op") == "close" and request.get("synthetic") is True:
        for key, issue in _keys(request):
            if not isinstance(issue, str) or issue not in SYNTHETIC_IDS:
                return {"status": "STOP", "issues": [{"key": key, "reason": "R82_SYNTHETIC_ID_REQUIRED"}]}
    return _process_close(request, work)
