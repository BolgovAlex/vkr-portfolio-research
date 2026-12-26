"""Внутренний прием содержимого одной книги. Вызов и его происхождение ведет Sol 2"""
import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r38.results.astra.inputs import (
    ROOT, batch, digest, hq, process, require, short,
)


def binding(call):
    """Проверка по независимой описи штаба без чтения папки завершенного вызова"""
    require(type(call) is process.PreparedCall, "PreparedCall required")
    model = call.slot["model"]
    require(model in ("H", "B", "M"), "foreign model")
    ref = short()["jobs"]["HBM".index(model)]
    require(call.job == {k:ref[k] for k in process.attempt.JOB_KEYS}
            and call.commitment == call.control_hash() == ref["control"]
            and len(call.files) == ref["files"], "full job or workspace commitment")
    require(batch.prior._job(call.slot, call.bound) == call.job, "account or forecast binding")
    process.attempt.check_command(call.job, call.description, call.files, call.required_environment)
    require(process.attempt.workspace_hash(call.files) == ref["workspace_sha256"], "workspace hash")
    return ref


def clean(call, ref, work):
    """Собрать и привязать новую папку до добавления доказательств"""
    path = Path(work)
    require(not path.exists() and not path.is_symlink(), "new verification path required")
    original, target = call.directory.resolve(), path.resolve()
    require(not target.is_relative_to(original) and not original.is_relative_to(target), "workspace overlap")
    slot, handoff, bound = hq.prepare(ref["model"])
    require(slot == call.slot and bound == call.bound, "canonical input mismatch")
    path.parent.mkdir(parents=True, exist_ok=True)
    plan = batch.evidence.coordinator.prepare(ROOT, slot, bound, path, mode="OWN")
    fresh = process.bind_prepared(ROOT, path, slot, handoff, bound)
    require(fresh.commitment == ref["control"] == call.commitment and fresh.job == call.job
            and fresh.files == call.files and fresh.description == call.description
            and fresh.required_environment == call.required_environment, "fresh workspace differs")
    require(all(plan[k] == ref[k] for k in ("slot", "model", "signal", "packet_lock_sha256", "matrices"))
            and list(plan["cases"]) == ref["cases"] and plan["positions"] == ref["active"]+ref["exits"]
            and plan["inventory_sha256"] == bound.inventory_sha256
            and plan["hashes"] == fresh.description["input_sha256"]
            and plan["environment"] == fresh.description["environment"]
            and plan["command"] == fresh.description["command"] and Path(plan["cwd"]) == fresh.directory
            and plan["mode"] == "OWN" and plan["authorization"] == "NOT_GRANTED" and plan["searches"] == 0,
            "coordinator plan differs")
    return plan


def contents(job, slot, bound, book):
    """Служебные файлы проверяет процесс R37, хеши квитанции относятся к математическим файлам"""
    require(book is not None, "missing book", "UNKNOWN")
    require(type(book) is process.batch.Book and book.slot == slot and book.bound == bound, "book input mismatch")
    payload = book.payload.copy() if type(book.payload) is dict else book.payload
    proofs = batch.split(slot["model"], payload)
    batch.prior._bind(book.receipt, job, proofs)
    require(book.receipt["status"] == "PASS", "receipt status",
            "UNKNOWN" if book.receipt["status"] == "UNKNOWN" else "STOP")
    require(bool(book.receipt["scope"].strip()), "empty receipt scope")
    return payload


def calculate(plan, slot, bound, payload):
    raw = batch._calculate(plan, payload)
    require(type(raw) is bytes and raw, "missing table", "UNKNOWN")
    counts = batch.evidence.counts(slot, bound, raw)
    require(counts["quantities"] == plan["positions"], "incomplete table")
    return raw


def derive(call, book, work):
    """Вернуть только байты полной таблицы. Внешний допуск и сравнение process_targets здесь не выполняются"""
    try:
        ref = binding(call)
        payload = contents(call.job, call.slot, call.bound, book)
        plan = clean(call, ref, work)
        return calculate(plan, call.slot, call.bound, payload)
    except FileNotFoundError as exc:
        raise process.batch.Refusal("missing verification input", "UNKNOWN") from exc
    except (KeyError, IndexError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error) as exc:
        raise ValueError("invalid verification input: "+type(exc).__name__) from exc
