"""Проверка всех пар BEGIN/END переданного префикса"""

from dataclasses import dataclass
import json

from .sources import SLOT_KEY, Refusal, digest, encode, require, sha_field


INVENTORY_FIELDS = ("ledger_sha256", "bound_sha256", "packet_lock_sha256")
FILES = {"forecast.json", "state.csv", "holdings.csv", "marks.csv"}
MODES = {"separate", "once"}
CASES = [f"{interp}/{kind}" for interp in ("separate", "once") for kind in ("exact", "binary64")]


@dataclass(frozen=True)
class Completed:
    begin: dict
    end: dict
    report: dict


def _object(value, fields, key, reason) -> dict:
    if type(value) is not dict or value.keys() != fields:
        raise Refusal("STOP", key, reason)
    return value


def _records(value, key) -> list:
    if type(value) is not list:
        raise Refusal("STOP", key, "неверный список записей")
    return value


def _remaining(index):
    m = index // 3
    return dict(decisions=72-index, kelly=192-4*(index-m), markowitz=96-4*m)


def _begin(begin, slot, key, index, previous_end, fields):
    begin = _object(begin, fields, key, "неверная схема BEGIN")
    require(begin["event"] == "BEGIN" and begin["mode"] == "OWN", key, "неверный BEGIN или режим OWN")
    require(begin["slot"] == slot, key, "нарушен порядок слотов в префиксе")
    require(begin["previous_sha256"] == previous_end, key, "BEGIN связан с другим предыдущим END книги")
    require(encode(begin["remaining"]) == encode(_remaining(index)), key, "неверный учебный остаток BEGIN")
    book = _object(begin["inputs"], {*INVENTORY_FIELDS, "hashes", "matrices"}, key, "неверная привязка файлов в BEGIN")
    for name in INVENTORY_FIELDS:
        sha_field(book[name], key, name)
    for name, keys in (("hashes", FILES), ("matrices", MODES)):
        part = _object(book[name], keys, key, f"неполный набор {name}")
        for label, value in part.items():
            sha_field(value, key, label)
    require(book["hashes"]["forecast.json"] == slot["forecast_sha256"], key, "в BEGIN другой прогноз")
    invoice = encode(dict(model=slot["model"], signal=slot["signal"], complete=True, hashes=book["hashes"])) + b"\n"
    require(book["ledger_sha256"] == book["bound_sha256"] == digest(invoice), key, "в BEGIN другая опись OWN")


def _end(end, begin, pins, key, fields):
    require(type(end) is dict and end.keys() == fields and end["event"] == "END", key, "нет завершенного END")
    begin_sha, end_sha = digest(encode(begin)), digest(encode(end))
    require(pins == dict(begin_sha256=begin_sha, end_sha256=end_sha)
            and end["begin_sha256"] == begin_sha, key, "нарушена связка BEGIN, END и их описи")
    status = end["status"]
    require(type(status) is str and status in ("PASS", "STOP", "UNKNOWN") and type(end["reason"]) is str,
            key, "неверный статус END")
    require(status == "PASS", key, end["reason"] or "шаг закрыт с отказом", str(status))
    require(type(end["exit_code"]) is int and end["exit_code"] == 0 and end["reason"] == ""
            and end["cases"] == CASES, key, "нет четырех завершенных представлений")
    for name in ("evidence_sha256", "targets_sha256"):
        sha_field(end[name], key, name)
    return begin_sha, end_sha


def _report(report, begin, end, begin_sha, end_sha, key):
    require(type(report) is dict, key, "нет квитанции завершенного шага")
    files, size = report.get("files"), report.get("size")
    slot = begin["slot"]
    required = {"certificates.json"} if slot["model"] == "M" else {"candidate.json", "proof.json"}
    require(type(files) is dict and files.keys() == required, key, "неполный набор исходных свидетельств")
    for label, value in files.items():
        sha_field(value, key, label)
    require(digest(encode(files)) == end["evidence_sha256"], key, "опись свидетельств отличается от END")
    require(type(size) is int and size >= 16, key, "неверное количество целых в квитанции")
    labels = {name: slot[name] for name in (*SLOT_KEY, "previous_slot")}
    inventory = {name: begin["inputs"][name] for name in INVENTORY_FIELDS}
    expected = dict(labels, inventory=inventory, scope="TEST_ONLY", authorization="NOT_GRANTED",
                    input_status="PASS", certificate_status="PASS", provenance_status="UNKNOWN",
                    response_binding="PASS", step_status="PASS", stage="END", submission="STOP", reason="",
                    searches=0, decision_issued=False, certificates=4, cases=CASES, exit_code=0,
                    begin_sha256=begin_sha, end_sha256=end_sha, previous_sha256=begin["previous_sha256"],
                    remaining=begin["remaining"], files=files, size=size, evidence_sha256=end["evidence_sha256"],
                    targets_sha256=end["targets_sha256"], last_confirmed_date=slot["signal"],
                    last_confirmed_slot=slot["slot"])
    require(encode(report) == encode(expected), key, "квитанция не совпадает с BEGIN, END и режимом TEST_ONLY")


def completed(inputs, schedule, slot, raw) -> Completed:
    """Проверить ровно завершенные шаги до текущего слота включительно"""
    key = tuple(slot[name] for name in SLOT_KEY)
    n = int(slot["slot"])
    state = _object(json.loads(raw), {"scope", "authorization", "journal", "manifest", "results"},
                    key, "неверная схема префикса")
    require(encode(state) == raw, key, "неверный канонический префикс")
    require(state["scope"] == "TEST_ONLY" and state["authorization"] == "NOT_GRANTED",
            key, "префикс вне TEST_ONLY")
    journal = _object(state["journal"], {"scope", "attempt_sha256", "environment", "events"}, key, "неверная схема журнала")
    manifest = _object(state["manifest"], {"scope", "attempt_sha256", "commitments"}, key, "неверная схема описи")
    attempt = inputs.notes["attempt_sha256"]
    require(journal["scope"] == manifest["scope"] == "SYNTHETIC"
            and journal["attempt_sha256"] == manifest["attempt_sha256"] == attempt,
            key, "другая попытка или режим журнала")
    require(digest(encode(journal["environment"])) == inputs.notes["environment_sha256"],
            key, "изменилась закрепленная среда журнала")
    events, commitments, results = (_records(value, key) for value in (journal["events"], manifest["commitments"], state["results"]))
    require(len(events) % 2 == 0, key, "незавершенный BEGIN")
    require(len(events) == 2*n and len(commitments) == len(results) == n,
            key, "неполный префикс или шаги за текущим слотом")
    ends = {}
    for index in range(n):
        expected = schedule[str(index+1)]
        step_key = tuple(expected[name] for name in SLOT_KEY)
        begin, end = events[2*index:2*index+2]
        _begin(begin, expected, step_key, index, ends.get(expected["previous_slot"]), inputs.own.BEGIN_FIELDS)
        begin_sha, end_sha = _end(end, begin, commitments[index], step_key, inputs.own.END_FIELDS)
        _report(results[index], begin, end, begin_sha, end_sha, step_key)
        ends[expected["slot"]] = end_sha
    return Completed(events[-2], events[-1], results[-1])
