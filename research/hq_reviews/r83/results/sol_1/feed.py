"""Датированная выдача одного снимка history для книги M"""

from copy import deepcopy
from datetime import date
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import struct
from typing import Any


ROOT = Path(__file__).resolve().parents[5]
SCENARIOS_PATH = ROOT / "research/hq_reviews/r59/results/sol_1/solver/scenarios.py"
SCENARIOS_SHA256 = "4c476af778f9deb8f299cb6181b6716d640b4853306aad98de05f0b4e925081b"
YEARS = ("2019", "2021")
FIELDS = {"year", "signal", "date", "active", "schedule", "model", "snapshot"}
WINDOW_FIELDS = {"year", "signal", "next_session", "end", "slot", "replaced"}
FORECAST_FIELDS = {"signal", "ids", "forecasts", "intervals", "ranks",
                   "training_dates", "last_train_exit", "weight"}


def load_scenarios():
    if sha256(SCENARIOS_PATH.read_bytes()).hexdigest() != SCENARIOS_SHA256:
        raise ImportError("не совпала версия сценарного преобразования R59")
    spec = spec_from_file_location("_r83_sol1_feed_scenarios", SCENARIOS_PATH)
    if spec is None or spec.loader is None:
        raise ImportError("не удалось загрузить сценарное преобразование R59")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scenarios = load_scenarios()


class FeedError(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.key = key


def require(condition, key, reason):
    if not condition:
        raise FeedError(key, reason)


def iso(value, key):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise FeedError(key, "ожидается дата ISO")


def check_window(window, year, signal, key):
    require(isinstance(window, dict) and window.keys() == WINDOW_FIELDS, key, "неполная или лишняя схема окна")
    require((window["year"], window["signal"]) == (year, signal), key, "окно другого старта или сигнала")
    start = f"{int(year) - 1}-12-31"
    opening, end = iso(window["next_session"], key), iso(window["end"], key)
    require(start <= signal < opening <= end <= f"{year}-12-31", key, "нарушены даты окна")
    slot = window["slot"]
    require(slot in tuple(str(i) for i in range(1, 13)) and (slot == "1") == (signal == start)
            and window["replaced"] in ("0", "1"), key, "неверный номер окна или признак замены")


def matrix_hash(rows):
    return sha256(b"".join(struct.pack("<16d", *row) for row in rows)).hexdigest()


def select(query) -> dict[str, Any]:
    """Проверить ровно одну переданную запись и вернуть ее поля без преобразования"""
    key = "query"
    try:
        require(isinstance(query, dict) and query.keys() == FIELDS, key, "другие поля запроса")
        year, signal = query["year"], iso(query["signal"], "query/signal")
        require(year in YEARS and query["model"] == "M", key, "ожидается книга M и один из двух стартов")
        key = f"{year}/{signal}"
        require(query["date"] == signal, key + "/date", "срез M нужен на дате решения")
        check_window(query["schedule"], year, signal, key + "/schedule")
        active = query["active"]
        require(isinstance(active, list) and len(active) == 16
                and all(isinstance(sid, str) and sid and sid == sid.strip() for sid in active)
                and len(set(active)) == 16, key + "/active", "ожидаются 16 разных кодов по порядку прогноза")
        snapshot = query["snapshot"]
        require(isinstance(snapshot, dict) and snapshot.keys() == {"forecast", "matrix_sha256"},
                key + "/snapshot", "нужен один снимок history")
        forecast = snapshot["forecast"]
        require(isinstance(forecast, dict) and forecast.keys() == FORECAST_FIELDS
                and isinstance(forecast["forecasts"], dict) and forecast["forecasts"].keys() == {"history"}
                and forecast["weight"] == "1/60", key + "/forecast", "ожидается только history с весом 1/60")
        hashes = snapshot["matrix_sha256"]
        require(isinstance(hashes, dict) and hashes.keys() == {"separate", "once"},
                key + "/matrix_sha256", "ожидаются хеши separate и once")
        json.dumps(snapshot, allow_nan=False)
        _, matrices = scenarios.build(forecast, signal, active)
        for mode, matrix in matrices.items():
            require(hashes[mode] == matrix_hash(matrix), key + f"/matrix_sha256/{mode}", "SHA-256 R81 отличается")
        return dict(status="OK", year=year, signal=signal, date=signal, active=active.copy(), payload=deepcopy(snapshot))
    except FeedError as error:
        return dict(status="STOP", issues=[dict(key=error.key, reason=str(error))])
    except (ValueError, TypeError, OverflowError) as error:
        return dict(status="STOP", issues=[dict(key=key + "/forecast", reason=str(error))])
