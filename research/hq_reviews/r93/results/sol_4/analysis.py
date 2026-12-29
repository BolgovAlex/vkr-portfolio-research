"""Сборочный интерфейс R93 для одного подтвержденного пути и пары путей"""

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from r93_sol4_execution import MODELS, YEARS, Issue, compare_rows, field, stop


def _load_r92():
    path = Path(__file__).resolve().parents[3] / "r92/results/sol_4/analysis.py"
    spec = spec_from_file_location("r93_sol4_r92_analysis", path)
    if spec is None or spec.loader is None:
        raise ImportError("Недоступен анализ Sol 4 из R92")
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


_r92 = _load_r92()


def summarize(path):
    return _r92.summarize(path)


def _require_ok(record, name):
    status = field(record, "status", name) if record.get("status") != "UNKNOWN" else "UNKNOWN"
    stop(status in {"OK", "STOP", "UNKNOWN"}, f"{name}/status", "INVALID_STATUS")
    observations = field(record, "issues", name)
    stop(isinstance(observations, list) and all(
        isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in ("key", "reason"))
        for item in observations
    ), f"{name}/issues", "EXPECTED_ISSUES_LIST")
    if status != "OK":
        issue = observations[0] if observations else {}
        raise Issue(status, f"{name}/{issue.get('key', 'status')}", issue.get("reason", "UNCONFIRMED_PATH"))
    stop(not observations, f"{name}/issues", "OK_PATH_HAS_ISSUES")


def _scope(left, right, year):
    calendar = field(left, "calendar", "left")
    stop(calendar == field(right, "calendar", "right"), "pair/calendar", "DIFFERENT_CALENDARS")
    try:
        dates = _r92._r84._calendar.calendar_index(year, calendar)["trading"]
    except ValueError as error:
        raise Issue("STOP", "pair/calendar", str(error)) from error
    ldays, rdays = (field(doc, "days", name) for name, doc in (("left", left), ("right", right)))
    stop(isinstance(ldays, list) and isinstance(rdays, list), "pair/days", "EXPECTED_DAY_LIST")
    count = len(ldays)
    stop(count == len(rdays), "pair/days", "DIFFERENT_PREFIX_LENGTHS")
    stop(count < len(dates), "pair/days", "PREFIX_OUTSIDE_CALENDAR")
    through = dates[count]
    for name, path in (("left", left), ("right", right)):
        if count < len(dates) - 1:
            stop(field(path, "prefix", name) is True, f"{name}/prefix", "UNMARKED_PREFIX")
            claimed = field(path, "available_through", name)
        else:
            claimed = path.get("available_through", through)
        stop(claimed == through, f"{name}/available_through", "PREFIX_BOUNDARY_MISMATCH")
    return dates[1:count + 1], through


def compare_pair(left, right):
    """Сравнивает собственные книги строго до переданной общей границы"""

    year = pair = through = transitions = None
    try:
        year = field(left, "year", "left")
        stop(year in YEARS and year == field(right, "year", "right"), "pair/year", "DIFFERENT_OR_UNSUPPORTED_YEARS")
        lmodel, rmodel = (field(doc, "model", name) for name, doc in (("left", left), ("right", right)))
        stop(lmodel in MODELS and rmodel in MODELS and lmodel != rmodel, "pair/model", "EXPECTED_DISTINCT_BOOKS")
        pair = f"{lmodel}-{rmodel}"
        _require_ok(left, "left")
        _require_ok(right, "right")
        dates, through = _scope(left, right, year)
        if not dates:
            transitions = 0
            raise Issue("UNKNOWN", "pair/days", "NO_COMMON_TRANSITION")
        lsum, rsum = summarize(left), summarize(right)
        _require_ok(lsum, "left/summarize")
        _require_ok(rsum, "right/summarize")
        stop(lsum["last_confirmed"] == rsum["last_confirmed"] == through, "pair/days", "UNCONFIRMED_BOUNDARY")
        result = compare_rows(lsum["orders"], rsum["orders"], year, lmodel, rmodel, dates)
        for side, source in (("left", lsum), ("right", rsum)):
            stop(all(result["totals"][f"{side}_{name}"] == source[name] for name in ("gross_micro", "fees_micro")),
                 f"{side}/summarize", "TOTAL_MONEY_CONFLICT")
        return result
    except Issue as error:
        return {
            "status": error.status, "year": year, "pair": pair, "through": through, "transitions": transitions,
            "issues": [{"key": error.key, "reason": str(error)}], "rows": [],
            "totals": {"gross_diff_micro": None, "fees_diff_micro": None, "quote_move_diff_micro": None,
                       "quote_move_diff_bp": None, "diff_bp_status": "UNKNOWN"},
        }
