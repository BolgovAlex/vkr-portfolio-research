"""Денежные вклады по трем способам капитализации R211"""

from decimal import Decimal as D, localcontext
from math import prod
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r211 import feed


def _known(values):
    return all(value is not None and value != "" for value in values)


def _components(period):
    row = period.get("log_bp") or {}
    fields = ("fee", "equity_share", "selection", "q_first", "r_second", "q_second", "r_first")
    if not _known(row.get(key) for key in fields):
        return None
    modes = {mode: feed.components(period, mode) for mode in feed.MODES}
    feed.require(all(v.is_finite() for row in modes.values() for v in row.values()), "вклад")
    return modes


def _sequential(segments, capital):
    result = {mode: dict.fromkeys(feed.KEYS, D(0)) for mode in feed.MODES}
    for x, z, modes in segments:
        other = capital / z
        weight = other * feed.logmean(x, z)
        for mode, parts in modes.items():
            for key, value in parts.items():
                result[mode][key] += weight * value
        capital = other * x
    return result


def _decimal(value):
    whole, _, frac = format(value if value else D(0), "f").partition(".")
    return f"{whole}.{frac.ljust(6, '0')}"


def _range(values):
    return dict(low=_decimal(min(values)), high=_decimal(max(values)))


def _unknown(why, delta=None):
    return dict(
        status="UNKNOWN", reason=why, delta_usd=None if delta is None else _decimal(delta),
        methods={}, ranges_usd={}, best_selection=None,
    )


def orders(c):
    """Вклады комиссии, доли и состава в разность конечного капитала в USD"""
    with localcontext() as ctx:
        ctx.prec = 50
        final = tuple((c.get(side) or {}).get("nav_usd") for side in ("left", "right"))
        if not _known(final):
            return _unknown("MISSING_FINAL_CAPITAL")
        left, right = map(D, final)
        weight = feed.logmean(left, right)
        delta = left - right

        total_modes = _components(c)
        years = c.get("years")
        if total_modes is None or not years:
            return _unknown("MISSING_COMPONENTS", delta)
        segments = []
        for y in years:
            modes = _components(y)
            capitals = ((y.get(side) or {}).get(key)
                        for side in ("left", "right") for key in ("open", "close"))
            if modes is None or not _known(capitals):
                return _unknown("MISSING_YEAR", delta)
            x, z = feed.factors(y)
            feed.require(x.is_finite() and z.is_finite() and min(x, z) > 0, "множитель")
            segments.append((x, z, modes))

        start = prod((z for _, z, _ in segments), start=feed.START)
        methods = {
            "global": {
                mode: {k: weight * v for k, v in parts.items()}
                for mode, parts in total_modes.items()
            },
            "forward": _sequential(segments, start),
            "reverse": _sequential(reversed(segments), start),
        }
        variants = [
            (method, mode, parts)
            for method, modes in methods.items() for mode, parts in modes.items()
        ]
        for _, _, parts in variants:
            feed.require(abs(sum(parts.values()) - delta) <= feed.CENT, "разность капитала")

        best_method, best_mode, best = max(variants, key=lambda variant: variant[2]["r"])
        ranges = {key: _range([parts[key] for _, _, parts in variants]) for key in feed.KEYS}
        ranges["without_q"] = _range([delta - parts["q"] for _, _, parts in variants])
        return dict(
            status="OK", delta_usd=_decimal(delta),
            methods={
                method: {
                    mode: {k: _decimal(v) for k, v in parts.items()}
                    for mode, parts in modes.items()
                }
                for method, modes in methods.items()
            },
            ranges_usd=ranges,
            best_selection=dict(
                method=best_method, mode=best_mode, r_usd=_decimal(best["r"]),
                gain_vs_global_mean_usd=_decimal(best["r"] - methods["global"]["mean"]["r"]),
            ),
        )


def _selection_check(result):
    if result["status"] != "OK":
        return dict(status="UNKNOWN", reason=result["reason"])
    delta = D(result["delta_usd"])
    if -feed.CENT <= delta <= feed.CENT:
        return dict(status="UNKNOWN", reason="NO_CLEAR_GAP")
    if delta > 0:
        return dict(status="NONE", reason="NO_NEGATIVE_GAP")
    with localcontext() as ctx:
        ctx.prec = 50
        differences = [
            D(parts["r"]) - delta
            for modes in result["methods"].values() for parts in modes.values()
        ]
    below = sum(v < -feed.CENT for v in differences)
    tied = sum(-feed.CENT <= v <= feed.CENT for v in differences)
    above = len(differences) - below - tied
    counts = dict(below=below, tied=tied, above=above)
    if above:
        return dict(status="FAIL", **counts)
    if tied:
        return dict(status="UNKNOWN", reason="WITHIN_CENT", **counts)
    return dict(status="PASS", **counts)


def _without_share(result):
    if result["status"] != "OK":
        return dict(status="UNKNOWN", reason=result["reason"])
    bounds = result["ranges_usd"]["without_q"]
    if D(bounds["low"]) > feed.CENT:
        return dict(status="POSITIVE")
    if D(bounds["high"]) < -feed.CENT:
        return dict(status="NEGATIVE")
    return dict(status="UNKNOWN", reason="NO_CLEAR_COMMON_SIGN")


def _usd(value):
    if value is None:
        return "UNKNOWN"
    return f"{D(value):,.2f}".replace(",", " ").replace(".", ",")


def _panel(cases, summary):
    rows = []
    for key, result in cases.items():
        numbers = []
        for component in ("fee", "q", "r", "without_q"):
            bounds = result["ranges_usd"].get(component)
            numbers.append(
                f'{_usd(bounds["low"])} до {_usd(bounds["high"])}' if bounds else "UNKNOWN"
            )
        rows.append([key.replace("/", " "), _usd(result["delta_usd"]), *numbers])
    bh = summary["selection_checks"]["STRICT"]
    answer = (
        f'На 270 месяцах STRICT в {bh["below"]} из 9 вариантов вклад состава B-H '
        'отрицательнее итоговой разницы'
        if "below" in bh else "Вклад состава B-H в STRICT не определен"
    )
    if summary["h_m_without_q"]["STRICT"]["status"] == "NEGATIVE":
        answer += ". После вычитания вклада доли результат H-M отрицателен во всех 9 вариантах"
    return dict(
        title="Доля акций, состав и комиссии в разнице капиталов",
        answer=answer,
        columns=[
            "Окно и пара", "Разница, USD", "Комиссии, USD", "Доля акций, USD",
            "Состав, USD", "Разница без вклада доли, USD",
        ],
        rows=rows,
        note=(
            "Левая книга минус правая, старт каждого счета 100 000 USD. Диапазон по трем "
            "способам капитализации и трем вариантам доли и состава. STRICT охватывает "
            "270 месяцев, FLAT - 300 месяцев с условным продолжением"
        ),
    )


def study():
    cases = {c["id"]: orders(c) for c in feed.cases()}
    summary = dict(
        selection_checks={window: _selection_check(cases[f"{window}/B-H"]) for window in feed.WINDOWS},
        h_m_without_q={window: _without_share(cases[f"{window}/H-M"]) for window in feed.WINDOWS},
    )
    return dict(cases=cases, summary=summary, panel=_panel(cases, summary))
