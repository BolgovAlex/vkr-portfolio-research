"""Искажения передачи до арифметики"""

import json

from .consumer import receive
from .sources import SLOT_KEY, Refusal, digest, encode, require


CASE_FIELDS = ("case", *SLOT_KEY, "scope", "authorization", "status", "last_accepted_date", "key", "reason",
               "arithmetic", "continuation")


def repin(job, state):
    """Искусственная внешняя фиксация для проверки содержимого префикса"""
    raw = encode(state)
    return dict(job, delivery=dict(job["delivery"], prefix=raw), prefix_sha256=digest(raw))


def link(state, index):
    begin, end = state["journal"]["events"][2*index:2*index+2]
    result = state["results"][index]
    pins = state["manifest"]["commitments"][index]
    begin_sha = digest(encode(begin))
    end["begin_sha256"] = begin_sha
    end_sha = digest(encode(end))
    pins.update(begin_sha256=begin_sha, end_sha256=end_sha)
    result.update(begin_sha256=begin_sha, end_sha256=end_sha)
    return end_sha


def altered_previous(job):
    prior = dict(job["previous"], snapshot_sha256="0"*64)
    origin = json.loads(job["delivery"]["origin"])
    origin["previous"]["snapshot_sha256"] = prior["snapshot_sha256"]
    return dict(job, previous=prior, delivery=dict(job["delivery"], origin=encode(origin)))


def _observe(fixtures, name, job, status, message):
    try:
        receive(fixtures.inputs.root, **job)
    except Refusal as error:
        require(error.status == status and message in str(error), ("cases", name), str(error))
        return dict(case=name, **{k: job["slot"][k] for k in SLOT_KEY}, scope="TEST_ONLY", authorization="NOT_GRANTED",
                    status=error.status, key="/".join(map(str, error.key)), reason=str(error),
                    last_accepted_date=error.last_accepted_date, arithmetic="NOT_RUN", continuation="0")
    raise Refusal("STOP", ("cases", name), "ожидался отказ без арифметики")


def examples(fixtures, requests):
    first, second, _, jan, _, _ = requests
    altered, _ = fixtures.samples.saved.prepare(("H", "2020-01-31"), cash_change=1)
    yield _observe(fixtures, "different_account", dict(jan, account=altered), "STOP", "файлы отличаются")
    yield _observe(fixtures, "real_budget_nonzero", dict(jan, real_limit=dict(jan["real_limit"], kelly=4)),
                   "STOP", "реальный лимит")
    yield _observe(fixtures, "boolean_limit", dict(jan, real_limit=dict(jan["real_limit"], kelly=False)),
                   "STOP", "реальный лимит")

    state = json.loads(jan["delivery"]["prefix"])
    state["journal"]["events"][0]["remaining"] = dict(jan["real_limit"])
    state["results"][0]["remaining"] = dict(jan["real_limit"])
    new_end = link(state, 0)
    state["journal"]["events"][-2]["previous_sha256"] = new_end
    state["results"][-1]["previous_sha256"] = new_end
    link(state, 3)
    yield _observe(fixtures, "zero_training_budget_in_earlier_step", repin(jan, state),
                   "STOP", "неверный учебный остаток")

    state = json.loads(jan["delivery"]["prefix"])
    state["journal"]["events"].pop()
    yield _observe(fixtures, "unfinished_begin", repin(jan, state), "STOP", "незавершенный BEGIN")

    state = json.loads(jan["delivery"]["prefix"])
    events = state["journal"]["events"]
    events[:4] = events[2:4] + events[:2]
    for sequence in (state["manifest"]["commitments"], state["results"]):
        sequence[0], sequence[1] = sequence[1], sequence[0]
    yield _observe(fixtures, "swapped_steps", repin(jan, state), "STOP", "нарушен порядок слотов")

    state = json.loads(jan["delivery"]["prefix"])
    prior_b = state["manifest"]["commitments"][1]["end_sha256"]
    state["journal"]["events"][-2]["previous_sha256"] = prior_b
    state["results"][-1]["previous_sha256"] = prior_b
    link(state, 3)
    yield _observe(fixtures, "foreign_book_end", repin(jan, state), "STOP", "другим предыдущим END книги")
    yield _observe(fixtures, "foreign_book_decision",
                   dict(first, delivery=dict(first["delivery"], decision=second["delivery"]["decision"],
                                             origin=second["delivery"]["origin"])),
                   "STOP", "документ решения другого")
    yield _observe(fixtures, "foreign_targets", dict(first, delivery=dict(first["delivery"],
                   targets=second["delivery"]["targets"])), "STOP", "для целей решения")
    yield _observe(fixtures, "snapshot_changed_with_origin", altered_previous(jan),
                   "STOP", "для документа предыдущего снимка")
    yield _observe(fixtures, "no_external_prefix_pin", dict(jan, prefix_sha256=None), "UNKNOWN", "префикса")
    yield _observe(fixtures, "no_external_snapshot_pin", dict(jan, previous_document_sha256=None),
                   "UNKNOWN", "документа предыдущего снимка")
    yield _observe(fixtures, "late_prefix", dict(first, delivery=dict(first["delivery"],
                   prefix=second["delivery"]["prefix"]), prefix_sha256=second["prefix_sha256"]),
                   "STOP", "шаги за текущим слотом")
    yield _observe(fixtures, "prefix_changed_under_fixed_pin", dict(jan, delivery=dict(jan["delivery"],
                   prefix=jan["delivery"]["prefix"]+b"\n")), "STOP", "SHA-256 отличается для префикса")
