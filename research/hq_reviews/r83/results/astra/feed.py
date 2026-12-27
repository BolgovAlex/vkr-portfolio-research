"""Один датированный снимок. В select нет обращения к файлам, позициям или другим датам"""

from copy import deepcopy
from hashlib import sha256
from importlib import import_module, util
import json
from pathlib import Path
import sys

from seals import SEALED

METHOD = {"H": "history", "B": "boosted_market"}
FIELDS = {"year", "signal", "date", "model", "schedule", "active", "snapshot"}
WINDOW = {"year", "signal", "next_session", "end", "slot", "replaced"}


def _forecast_checker():
    """Подключаем только проверку датированного документа R66 и ее зависимости"""
    folder = Path(__file__).resolve().parents[3]/"r66/results/astra/kelly"
    files = {
        "__init__": "6670189b59b4a3ce2394b99f9d4904d55f1f8d58de5eecd4abfe98767ba59a71",
        "common": "1e5e961ca8142fe1ad8c19654fd594fe909512ecfd299f0950e13f5b39319909",
        "scenarios": "9f4c395120d3b50ffb7eacc265baa96d8b05062127eeffcc61ff5f8fee2a4a23",
        "task": "80375ff77bbb4f6e457b734d3f8dbd982f1e1b588bf5254712ec365bf52024aa",
    }
    for name, pin in files.items():
        path = folder/(name+".py")
        if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != pin:
            raise ImportError(name)
    name = "_r83_forecast_" + str(id(files))
    spec = util.spec_from_file_location(name, folder/"__init__.py", submodule_search_locations=[str(folder)])
    if spec is None or spec.loader is None:
        raise ImportError("R66")
    pkg = util.module_from_spec(spec)
    sys.modules[name] = pkg
    spec.loader.exec_module(pkg)
    return import_module(name+".task").forecast


_forecast = _forecast_checker()


def checksum(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def stop(key, reason):
    return {"status": "STOP", "issues": [{"key": key, "reason": reason}]}


def select(query) -> dict:
    where = "query"
    try:
        if type(query) is not dict or set(query) != FIELDS:
            return stop(where, "query fields")
        year, signal, model = (query[k] for k in ("year", "signal", "model"))
        if not all(type(v) is str for v in (year, signal, model, query["date"])):
            return stop(where, "string keys")
        where = f"{year}/{signal}/{model}"
        if year not in ("2019", "2021") or query["date"] != signal or model not in METHOD:
            return stop(where, "signal identity")
        w, active, snapshot = query["schedule"], query["active"], query["snapshot"]
        if (type(w) is not dict or set(w) != WINDOW or not all(type(v) is str for v in w.values())
                or w["year"] != year or w["signal"] != signal or not signal < w["next_session"] <= w["end"]):
            return stop(where+"/schedule", "window identity")
        if type(snapshot) is not dict or set(snapshot) != {"forecast", "matrix_sha256"}:
            return stop(where+"/snapshot", "one method expected")
        doc = snapshot["forecast"]
        if (type(doc) is not dict or type(active) is not list or len(active) != 16
                or active != doc["ids"] or len(set(active)) != 16):
            return stop(where+"/active", "ordered columns")
        if doc["signal"] != signal or list(doc["forecasts"]) != [METHOD[model]]:
            return stop(where+"/forecast", "dated method")
        _forecast((model, signal), doc, snapshot["matrix_sha256"])
        # Числовые хеши не привязаны к кодам. Проверяем весь запрос по отдельному эталону
        if checksum(query) not in SEALED:
            return stop(where, "unbound window or document")
        return dict(status="OK", year=year, signal=signal, date=signal,
                    active=active.copy(), payload=deepcopy(snapshot))
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as err:
        if hasattr(err, "body"):
            detail = getattr(err, "body")
            return stop("/".join([where, *map(str, detail["key"][2:])]), detail["reason"])
        return stop(where, "invalid snapshot or fields")
