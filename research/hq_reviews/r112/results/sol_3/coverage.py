"""Совместное представление исхода S03 и отдельного условного пути S04."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_HOLDER_FILE = Path(__file__).resolve().parents[3] / "r111/results/sol_3/holder.py"
_spec = spec_from_file_location("r112_sol3_r111_holder", _HOLDER_FILE)
_holder = module_from_spec(_spec)
_spec.loader.exec_module(_holder)

PATH_FIELDS = _holder.PATH_FIELDS
EVENT_FIELDS = _holder.EVENT_FIELDS
PATH_STATUSES = _holder.STATUSES
OUTCOME_STATES = ("KNOWN", "STATUS", "END", "TIME", "VALUE", "NO_ROW")


def combine(
    state: str,
    path: dict[str, str] | None,
    events: list[dict[str, str]],
) -> tuple[bool, str, int, int, int]:
    """Возвращает наблюдаемость цены, статус пути и три счетчика событий."""
    if type(state) is not str or state not in OUTCOME_STATES:
        raise ValueError(f"неизвестное состояние S03 {state!r}")
    status = _holder.classify(path, events)
    return (
        state == "KNOWN", status, len(events),
        sum(row["cash_failure"] == "1" for row in events),
        sum(row["basis_failure"] == "1" for row in events),
    )
