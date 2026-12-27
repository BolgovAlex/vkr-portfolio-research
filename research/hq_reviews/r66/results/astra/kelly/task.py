"""Датированный вход и его байтовое представление в рабочей папке"""
from pathlib import Path
import re
from typing import NamedTuple
from fractions import Fraction

from .common import (HOLDINGS, MARKS, MODELS, STATE, digest, encode, read_json,
                     require, rows, same_keys, table)
from .scenarios import matrices, state

PROGRAM = ("solve.py", "kelly/__init__.py", "kelly/common.py", "kelly/scenarios.py",
           "kelly/geometry.py", "kelly/proof.py", "kelly/search.py", "kelly/task.py")
INPUT = ("input/state.csv", "input/marks.csv", "input/holdings.csv", "input/forecast.json")
FORECAST = "signal ids training_dates last_train_exit intervals weight ranks forecasts".split()
REQUEST = "op model date state quotes holdings forecast matrix_sha256".split()


class Case(NamedTuple):
    key: tuple
    ids: list
    positions: dict
    nav: Fraction
    matrices: dict
    source: dict


def schema(row, fields, key):
    require(type(row) is dict, key, "object expected")
    same_keys(key, row, fields, "column")
    for field in fields:
        value = row[field]
        require(type(value) is str and value and value.strip() == value, key+(field,), "CSV value")
        if field.endswith("_usd"):
            digits = 2 if field == "mark_usd" else 6
            require(re.fullmatch(r"[0-9]+(?:\.[0-9]{1," + str(digits) + "})?", value),
                    key+(field,), "USD scale")
        if field == "held_shares":
            require(re.fullmatch("[0-9]+", value), key+(field,), "whole shares")


def forecast(key, doc: dict, expected: dict):
    require(type(doc) is dict and type(expected) is dict, key, "forecast or matrix hashes")
    same_keys(key, doc, FORECAST, "forecast field")
    ids = doc["ids"]
    require(type(ids) is list and all(type(s) is str and s and s.strip() == s for s in ids),
            key, "ids")
    require(doc["weight"] == "1/60" and type(doc["forecasts"]) is dict, key, "scenario weight or method")
    for name in ("intervals", "ranks", "training_dates"):
        require(type(doc[name]) is list, key+(name,), "list expected")
    require(all(type(row) is list and len(row) == 3 for row in doc["intervals"]),
            key, "interval fields")
    result = matrices(key, doc)
    spans = doc["intervals"]
    require(doc["training_dates"] == [spans[0][0], spans[-1][0]]
            and all(a[1] < b[0] and a[2] == b[1] for a, b in zip(spans, spans[1:])),
            key, "training dates or interval chain")
    same_keys(key, expected, result, "matrix mode")
    for mode, item in result.items():
        require(item["sha256"] == expected[mode], key+(mode,), "matrix SHA-256")
    return result


def pack(req, next_session):
    key = req["model"], req["date"]
    require(key[0] in MODELS and req["op"] in ("stage", "verify"), key, "model or operation")
    same_keys(key, req, REQUEST, "request field")
    balance, quotes, holdings = req["state"], req["quotes"], req["holdings"]
    schema(balance, STATE, key+("state",))
    require((balance["model"], balance["signal"]) == key, key, "state identity")
    for name, records, fields in (("marks", quotes, MARKS), ("holdings", holdings, HOLDINGS)):
        require(type(records) is list, key+(name,), "list expected")
        for i, record in enumerate(records):
            schema(record, fields, key+(name, i))
    doc = req["forecast"]
    mats = forecast(key, doc, req["matrix_sha256"])
    ids = doc["ids"]
    positions, nav = state(key, balance, ids, quotes, holdings, next_session)
    files = {"input/state.csv": table(STATE, [balance]), "input/marks.csv": table(MARKS, quotes),
             "input/holdings.csv": table(HOLDINGS, holdings), "input/forecast.json": encode(doc)}
    source = dict(key=list(key), ids=ids, next_session=next_session, matrix_sha256=req["matrix_sha256"],
                  request_sha256=digest(encode(dict(req, op="stage"))),
                  inputs={s: digest(v) for s, v in files.items()})
    return Case(key, ids, positions, nav, mats, source), files


def layout(root, req, next_session):
    task, files = pack(req, next_session)
    for name in PROGRAM:
        path = root / name
        require(path.is_file() and not path.is_symlink(), (name,), "program source")
        files[name] = path.read_bytes()
    pins = {k: digest(v) for k, v in files.items()}
    files["plan.json"] = encode(dict(source=task.source, files=pins))
    return task, files


def tree(work, expected):
    """Только фиксированные относительные пути, без переходов по ссылкам"""
    dirs = {str(Path(x).parent) for x in expected} - {"."}
    require(work.is_dir() and not work.is_symlink(), ("work",), "missing or linked workspace")
    for name in [".", *sorted(dirs)]:
        base = work / name
        require(base.is_dir() and not base.is_symlink(), (name,), "missing or linked directory")
        for p in sorted(base.iterdir()):
            rel = p.relative_to(work).as_posix()
            require(not p.is_symlink(), (rel,), "linked entry")
            if rel in dirs:
                require(p.is_dir(), (rel,), "directory expected")
            else:
                require(rel in expected and p.is_file() and p.stat().st_nlink == 1, (rel,), "unexpected entry")
    for name in sorted(expected):
        require((work / name).is_file(), (name,), "missing file")


def read_task(work, plan_hash):
    """Один и тот же разбор файлов при подготовке и перед будущим поиском"""
    names = (*PROGRAM, *INPUT)
    tree(work, (*names, "plan.json"))
    require(digest((work / "plan.json").read_bytes()) == plan_hash, ("plan.json",), "plan digest")
    plan = read_json(work / "plan.json")
    same_keys(("plan.json",), plan["files"], names, "input or program")
    for name in names:
        require(digest((work / name).read_bytes()) == plan["files"][name], (name,), "file digest")
    folder = work / "input"
    source = plan["source"]
    model, day = source["key"]
    balances = list(rows(folder / "state.csv", STATE))
    require(len(balances) == 1, (model, day), "one balance")
    req = dict(op="stage", model=model, date=day, state=balances[0],
               quotes=list(rows(folder / "marks.csv", MARKS)),
               holdings=list(rows(folder / "holdings.csv", HOLDINGS)),
               forecast=read_json(folder / "forecast.json"), matrix_sha256=source["matrix_sha256"])
    task, _ = pack(req, source["next_session"])
    require(encode(task.source) == encode(source), task.key, "request binding")
    return task


def source_record(task, plan_hash):
    return dict(task.source, plan_sha256=plan_hash)
