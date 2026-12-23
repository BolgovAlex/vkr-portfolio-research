"""Заменяемый обработчик R30 поверх опубликованного process_window R28"""

from research.hq_reviews.r28.results.terra_b import r28_terra_b as producer

from .bridge import DAY_FIELDS
from .pinned import decode, digest


def verify_call(bundle, slot, day, day_sha256, queue, positions, phase):
    document = decode(day)
    if digest(day) != day_sha256 or set(document) != DAY_FIELDS or document["slot"] != slot:
        raise ValueError("unproved_day_document")
    current, model, signal = document["date"], slot["model"], slot["signal"]
    catalog, window = bundle.catalog, bundle.window
    before = window.restore_checkpoint(catalog, model, queue, document["queue_sha256"])
    if before["asof"] != document["previous_date"]:
        raise ValueError("day_queue_date_mismatch")
    dates = [signal, *catalog.sessions[signal]]
    previous_index = dates.index(current) - 1
    if previous_index < 0 or dates[previous_index] != before["asof"]:
        raise ValueError("not_the_next_session")
    scope = before["scope"]
    window.position_document(positions, document["positions_sha256"], model, current, scope, catalog.universe[signal])
    window.phase_document(phase, document["phase_sha256"], model, current, scope)
    return document


def archive_step(bundle):
    """Локальный потребитель для архива и аналогичных искусственных входов без исключения"""
    def handle(root, slot, day, day_sha256, queue, positions, phase, *, synthetic=False):
        if synthetic:
            raise ValueError("separate_condition_fixture_required")
        doc = verify_call(bundle, slot, day, day_sha256, queue, positions, phase)
        current = doc["date"]
        pos_sha, phase_sha = doc["positions_sha256"], doc["phase_sha256"]

        def exact(date, data, pin):
            if date != current:
                raise ValueError("other_session_requested")
            return data, pin

        result = producer.process_window(
            bundle, slot["model"], slot["signal"], current, queue, doc["queue_sha256"],
            lambda date: exact(date, positions, pos_sha), lambda date: exact(date, phase, phase_sha),
            position_pins={current: pos_sha}, phase_pins={current: phase_sha}, accept_fixed_tape=True,
        )
        return dict(result=result, evidence=None, evidence_sha256=None)
    return handle
