"""Проверенный календарный модуль из принятой роли R101"""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


FILE = Path(__file__).resolve().parents[3] / "r101/results/sol_2/calendar_inputs.py"
PACKAGE = Path(__file__).resolve().parents[2]
ROOT = Path(__file__).resolve().parents[5]


def load():
    manifest = {}
    for line in (PACKAGE / "sol_2.sha256").read_text(encoding="utf-8").splitlines():
        checksum, path = line.split(maxsplit=1)
        manifest[path] = checksum
    if sha256(FILE.read_bytes()).hexdigest() != manifest[str(FILE.relative_to(ROOT))]:
        raise ImportError("Нарушена опись календарного модуля R101")
    spec = spec_from_file_location("_r102_r101_calendar", FILE)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_calendar = load()
HORIZONS, add_month, timeline = _calendar.HORIZONS, _calendar.add_month, _calendar.timeline
