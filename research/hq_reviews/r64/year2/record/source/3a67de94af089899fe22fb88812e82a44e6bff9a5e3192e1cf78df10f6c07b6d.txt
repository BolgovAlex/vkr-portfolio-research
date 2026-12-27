"""Файлы одной задачи и хеши ее входов"""

import csv
from hashlib import sha256
from io import StringIO
import json

from .account import json_document, require


INPUTS = ("state.csv", "holdings.csv", "marks.csv", "forecast.json")
RUNTIME = ("solve.py", "solver/__init__.py", "solver/account.py", "solver/certificate.py", "solver/future.py",
           "solver/proof.py", "solver/requirements.txt", "solver/scenarios.py", "solver/search.py", "solver/wire.py")
COMMAND = ("-I", "-B", "solve.py")
PLAN = "plan.json"
OUTPUT = ("evidence/candidates.json", "evidence/certificates.json", "evidence/targets.csv")


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str, allow_nan=False) + "\n").encode()


def csv_bytes(columns, rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return stream.getvalue().encode()


def hash_bytes(raw):
    return sha256(raw).hexdigest()


def file_in(work, name, key):
    path = work / name
    require(not path.is_symlink() and path.resolve() == work.resolve() / name, (*key, name),
            "ссылка или файл вне рабочего каталога")
    require(path.is_file(), (*key, name), "отсутствует файл", "UNKNOWN")
    return path


def checked_plan(work, key, expected=None):
    plan = json_document(file_in(work, PLAN, key), key)
    require(isinstance(plan, dict) and isinstance(plan.get("files"), dict), (*key, PLAN), "неверная опись")
    require((plan.get("model"), plan.get("date")) == key, (*key, PLAN), "опись другой книги или даты")
    require(plan["files"].keys() == set(INPUTS + RUNTIME), (*key, PLAN), "неполный или лишний набор файлов")
    if expected is not None:
        require(plan == expected, (*key, PLAN), "подготовка принадлежит другому запросу или версии программы")
    for name in INPUTS + RUNTIME:
        path = file_in(work, name, key)
        require(hash_bytes(path.read_bytes()) == plan["files"][name], (*key, name), "отличается SHA-256 входа")
    return plan
