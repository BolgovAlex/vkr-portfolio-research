"""Преобразование датированных событий для передачи между процессами."""

from dataclasses import replace
from types import SimpleNamespace

from pandas import DataFrame


def normalize_archive(archive):
    """Сохранить поля и типы значений динамических строк pandas."""
    marks, events, *rest = archive.tape
    wire_events = {
        day: {
            security_id: (
                SimpleNamespace(**row._asdict())
                if type(row).__module__ == DataFrame.__module__
                and hasattr(row, "_asdict")
                else row
            )
            for security_id, row in rows.items()
        }
        for day, rows in events.items()
    }
    return replace(archive, tape=(marks, wire_events, *rest))
