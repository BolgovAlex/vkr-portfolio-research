"""Интерфейс R93 для разбора одной книги и сравнения двух книг."""

from hashlib import sha256
import importlib.util
from pathlib import Path
import sys

from pairing import Book, PairError, UNKNOWN, reconcile, require


def _load_r92():
    path = Path(__file__).resolve().parents[3] / "r92/results/sol_3/analysis.py"
    pin = "7be6b2a26837f7d51d172504bb8b79fbc19f4b406c42d4dca662e504875e3e48"
    if sha256(path.read_bytes()).hexdigest() != pin:
        raise ImportError("R92_SOL3_ANALYSIS_HASH_MISMATCH")
    name = "_r93_sol3_pinned_r92_analysis"
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(result)
    finally:
        sys.path.pop(0)
    return result


R92 = _load_r92()
MODELS = ("H", "B", "M")
YEARS = ("2019", "2021")


def summarize(path):
    """Формат и проверки принятой функции R92 без изменений."""
    return R92.summarize(path)


def _path_header(path, name):
    require(isinstance(path, dict), name, "EXPECTED_PATH_OBJECT")
    year, model = path.get("year"), path.get("model")
    require(year in YEARS and model in MODELS, name, "INVALID_YEAR_OR_MODEL")
    state, issues = path.get("status"), path.get("issues")
    require(state in ("OK", "STOP", UNKNOWN) and isinstance(issues, list),
            name, "INVALID_PATH_STATUS_OR_ISSUES")
    if state != "OK":
        issue = issues[0] if issues else None
        require(isinstance(issue, dict) and isinstance(issue.get("key"), str)
                and isinstance(issue.get("reason"), str), name, "MISSING_PATH_FAILURE_REASON")
        raise PairError(state, f"{name}/{issue['key']}", issue["reason"])
    require(not issues, name, "OK_PATH_WITH_ISSUES")
    return year, model


def _extent(path, calendar, name):
    days = path.get("days")
    require(isinstance(days, list), name, "EXPECTED_CONFIRMED_DAYS", UNKNOWN)
    prefix = path.get("prefix", False)
    require(type(prefix) is bool, name, "INVALID_PREFIX_FLAG")
    cap = path.get("available_through")
    if cap is None:
        if not days:
            return calendar.start, 0
        require(not prefix and len(days) == len(calendar.sessions), name, "MISSING_AVAILABLE_THROUGH", UNKNOWN)
        cap = calendar.end
    require(isinstance(cap, str), name, "INVALID_AVAILABLE_THROUGH")
    dates = (calendar.start, *calendar.sessions)
    require(cap in dates, name, "BOUNDARY_IS_NOT_A_TRADING_CLOSE")
    n = dates.index(cap)
    require(n == len(days), name, "DAYS_DO_NOT_MATCH_DECLARED_BOUNDARY")
    require(n == len(calendar.sessions) or prefix or n == 0, name, "TRUNCATED_PATH_WITHOUT_PREFIX_FLAG")
    return cap, n


def _result_book(report, calendar):
    return Book(
        year=report["year"], model=report["model"], start=calendar.start, signals=calendar.signals,
        days=tuple(report["days"]), events=tuple(report["events"]), claims=tuple(report["claims"]),
        opening_claims_micro=report["initial_open_micro"],
    )


def compare_pair(left, right):
    """Сравнить две книги только на заранее выровненной подтвержденной границе."""
    year, pair, through, transitions = None, None, None, 0
    try:
        y_a, a = _path_header(left, "left")
        y_b, b = _path_header(right, "right")
        pair = f"{a}-{b}"
        require(a != b, pair, "EXPECTED_DISTINCT_MODELS")
        require(y_a == y_b, pair, "CROSS_YEAR_PAIR")
        year = y_a
        dates = left.get("calendar")
        require(dates is not None and right.get("calendar") is not None, pair, "MISSING_CALENDAR", UNKNOWN)
        require(dates == right["calendar"], pair, "DIFFERENT_COMPARISON_CALENDARS")
        calendar = R92.Calendar(year, dates)
        ac, an = _extent(left, calendar, "left")
        bc, bn = _extent(right, calendar, "right")
        require((ac, an) == (bc, bn), pair, "DIFFERENT_COMPARISON_BOUNDARIES")
        through = calendar.start if not an else None
        require(an > 0, pair, "NO_COMMON_TRANSITION", UNKNOWN)
        first, second = summarize(left), summarize(right)
        transitions = min(first.get("confirmed_days", 0), second.get("confirmed_days", 0))
        through = calendar.sessions[transitions - 1] if transitions else calendar.start
        for model, report in ((a, first), (b, second)):
            if report["status"] != "OK":
                issue = report["issues"][0]
                raise PairError(report["status"], f"{model}/{issue['key']}", issue["reason"])
            require(report["confirmed_days"] == an and report["last_confirmed_date"] == ac,
                    model, "AUDITED_PATH_DIFFERS_FROM_DECLARED_BOUNDARY")
        # До парной сверки подтверждены отдельные книги, а не их парные тождества
        through, transitions = calendar.start, 0
        return reconcile(_result_book(first, calendar), _result_book(second, calendar))
    except R92.AuditError as error:
        return {"status": error.status, "issues": [error.issue], "year": year, "pair": pair,
                "through": through, "transitions": transitions, "rows": [], "totals": {}}
    except PairError as error:
        return {"status": error.status, "issues": [error.issue], "year": year, "pair": pair,
                "through": through, "transitions": transitions, "rows": [], "totals": {}}
