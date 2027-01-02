"""Календарное сравнение целых акций R67 и счетов на долях R133."""

import sys
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r216 import feed


BP = 10000
OPEN_USD = Fraction(100000)
THRESHOLD_BP = 50
YEARS = tuple(str(year) for year in range(1997, 2022))
BASE_YEARS = YEARS[:YEARS.index("2019")]
FULL_END = "2020-12-31"


def _gap(status, reason):
    return {"status": status, "reason": reason}


def _severity(statuses):
    if "STOP" in statuses:
        return "STOP"
    return "UNKNOWN" if "UNKNOWN" in statuses else "OK"


def _sign(ratio):
    return (ratio > 1) - (ratio < 1)


def _effect(ratio):
    return {"ratio": str(ratio), "excess_bp": str((ratio - 1) * BP), "sign": _sign(ratio)}


def _year_money(value):
    if value in ("", "UNKNOWN", None):
        raise KeyError("годовая оценка")
    amount = Fraction(value)
    feed.require(amount > 0, "неположительная годовая оценка")
    return amount


def _year_records(source):
    if source is None:
        raise KeyError("годовые оценки")
    feed.require(isinstance(source, dict), "формат годовых оценок")
    if set(YEARS) - source.keys():
        raise KeyError("пропуск года")
    feed.require(source.keys() == set(YEARS), "период годовых оценок")
    years, factors = {}, {}
    previous = None
    for key in YEARS:
        year = source[key]
        scope = "STRICT" if key in BASE_YEARS else "FLAT"
        started, ended = date.fromisoformat(year["start"]), date.fromisoformat(year["end"])
        feed.require(
            (started.year, ended.year) == (int(key) - 1, int(key))
            and year["scope"] == scope
            and (previous is None or previous["end"] == year["start"]),
            "даты или область годовой оценки",
        )
        ready, substitutions = {}, {}
        for name in feed.BOOKS:
            book = year["books"][name]
            opening = _year_money(book["open"])
            _year_money(book["close"])
            if previous is not None:
                feed.require(opening == _year_money(previous["books"][name]["close"]), "разрыв годовых капиталов")
            ready[name], substitutions[name] = book["ready"], book["substitutions"]
            feed.require(
                type(ready[name]) is int and 0 <= ready[name] <= 12
                and type(substitutions[name]) is int and substitutions[name] >= 0,
                "годовые счетчики",
            )
        factors[key] = {pair: feed.factor(year, pair) for pair in feed.PAIRS}
        years[key] = {
            "start": year["start"],
            "end": year["end"],
            "scope": scope,
            "ready": ready,
            "substitutions": substitutions,
            "pairs": {pair: _effect(ratio) for pair, ratio in factors[key].items()},
        }
        previous = year
    feed.require(
        (years["2020"]["start"], years["2020"]["end"]) == (feed.START, FULL_END),
        "границы 2020 года",
    )
    return years, factors


def _distribution(series, effect_2020):
    if not series:
        return _gap("UNKNOWN", "пустой набор календарных лет") | {"n_years": 0}
    values = tuple(effect for _, effect in series)
    low, high = min(values), max(values)
    above = sum(value > THRESHOLD_BP for value in values)
    larger = sum(value > effect_2020 for value in values)
    tied = values.count(effect_2020)
    return {
        "status": "OK",
        "n_years": len(values),
        "positive": sum(value > 0 for value in values),
        "zero": values.count(0),
        "negative": sum(value < 0 for value in values),
        "above_50_bp": above,
        "share_above_50_bp": str(Fraction(above, len(values))),
        "median_bp": str(median(values)),
        "low": {"years": [year for year, value in series if value == low], "excess_bp": str(low)},
        "high": {"years": [year for year, value in series if value == high], "excess_bp": str(high)},
        "position_2020": {
            "larger": larger,
            "equal": tied,
            "smaller": len(values) - larger - tied,
            "rank_from_top": {"low": larger + 1, "high": larger + tied + 1},
            "n_with_2020": len(values) + 1,
        },
    }


def _reference(source, years, factors):
    first, last = source[BASE_YEARS[0]], source[BASE_YEARS[-1]]
    span = {
        "books": {
            name: {"open": first["books"][name]["open"], "close": last["books"][name]["close"]}
            for name in feed.BOOKS
        },
    }
    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        base = [(year, (factors[year][pair] - 1) * BP) for year in BASE_YEARS]
        ready = [
            (year, value) for year, value in base
            if years[year]["ready"][left] == years[year]["ready"][right] == 12
        ]
        year_ratio = factors["2020"][pair]
        year_effect = (year_ratio - 1) * BP
        cumulative = feed.factor(span, pair)
        pairs[pair] = {
            "all_years": _distribution(base, year_effect),
            "full_ready": _distribution(ready, year_effect),
            "cumulative": _effect(cumulative) | {"same_sign_as_2020": _sign(cumulative) == _sign(year_ratio)},
        }

    all_ready = [year for year in BASE_YEARS if all(years[year]["ready"][name] == 12 for name in feed.BOOKS)]
    simultaneous = {}
    for key, sample in (("all_years", BASE_YEARS), ("full_ready", all_ready)):
        wins = sum(factors[year]["B-H"] > 1 and factors[year]["B-M"] > 1 for year in sample)
        simultaneous[key] = {"n_years": len(sample), "wins": wins}
    return {
        "start": first["start"],
        "end": last["end"],
        "pairs": pairs,
        "simultaneous_b_wins": simultaneous,
    }


def _comparison(year, factors, snapshot):
    books = {}
    for name in feed.BOOKS:
        book = year["books"][name]
        opened, closed = _year_money(book["open"]), _year_money(book["close"])
        books[name] = {
            "open_usd": str(opened),
            "close_usd": str(closed),
            "factor": str(closed / opened),
            "ready": book["ready"],
            "substitutions": book["substitutions"],
        }

    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        full = factors[pair]
        close_left, close_right = (Fraction(books[name]["close_usd"]) for name in (left, right))
        close_only = close_left / close_right
        row = {
            "r133": _effect(full),
            "closing_only": _effect(close_only) | {
                "delta_usd": str(close_left - close_right),
                "minus_normalized_bp": str((close_only - full) * BP),
                "sign_changed": _sign(close_only) != _sign(full),
            },
        }
        r67 = snapshot[pair]
        if r67["status"] == "OK":
            whole = Fraction(r67["ratio"])
            row.update(
                status="OK",
                r67=_effect(whole),
                same_sign=_sign(whole) == _sign(full),
                r67_minus_r133_bp=str((whole - full) * BP),
                relative_shift_r67_to_r133_bp=str((full / whole - 1) * BP),
            )
        else:
            row.update(_gap(r67["status"], "нет согласованного снимка R67"))
        pairs[pair] = row
    return {"start": year["start"], "end": year["end"], "scope": year["scope"], "books": books, "pairs": pairs}


def _history(source, snapshot):
    years, factors = _year_records(source)
    comparison = _comparison(source["2020"], factors["2020"], snapshot)
    status = _severity([pair["status"] for pair in comparison["pairs"].values()])
    result = {
        "status": status,
        "years": years,
        "comparison_2020": comparison,
        "reference": _reference(source, years, factors),
    }
    if status != "OK":
        result["reason"] = "см. статусы сравнения за 2020 год"
    return result


def _snapshot_books(c):
    values, books = {}, {}
    for name in feed.BOOKS:
        try:
            nav = c["books"][name]["nav"]
            if nav is None or nav == "UNKNOWN":
                raise KeyError("капитал")
            feed.require(type(nav) is int and nav > 0, "капитал в целых миллионных USD")
        except KeyError:
            books[name] = _gap("UNKNOWN", "нет капитала на снимке")
            continue
        except ValueError:
            books[name] = _gap("STOP", "противоречие оценки капитала на снимке")
            continue
        values[name] = Fraction(nav, feed.USD)
        factor = values[name] / OPEN_USD
        books[name] = {
            "status": "OK", "nav_usd": str(values[name]), "factor": str(factor),
            "return_bp": str((factor - 1) * BP),
        }
    return books, values


def calendar(c):
    """Накопленные темпы R67, в конце также календарные сопоставления R133."""
    try:
        mark, phase = c["id"], c["phase"]
        feed.require(
            date.fromisoformat(mark).isoformat() == mark and feed.START < mark <= feed.FINAL
            and phase == ("MODEL" if mark <= feed.CUT else "PLAN_CLOSE_3"),
            "календарь снимка или фаза",
        )
    except KeyError:
        return _gap("UNKNOWN", "нет даты или фазы снимка") | {"pairs": {}}
    except (ValueError, TypeError):
        return _gap("STOP", "противоречие даты или фазы снимка") | {"pairs": {}}

    books, values = _snapshot_books(c)
    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        if left in values and right in values:
            pairs[pair] = _effect(values[left] / values[right]) | {
                "status": "OK", "delta_usd": str(values[left] - values[right]),
            }
        else:
            status = _severity((books[left]["status"], books[right]["status"]))
            pairs[pair] = _gap(status, "нет согласованных капиталов пары")
    status = _severity([pair["status"] for pair in pairs.values()])
    result = {"status": status, "start": feed.START, "end": mark, "phase": phase, "books": books, "pairs": pairs}
    if mark == feed.FINAL:
        try:
            result["history"] = _history(c["history"], pairs)
        except KeyError:
            result["history"] = _gap("UNKNOWN", "нет части календарных оценок")
        except (ValueError, ArithmeticError, TypeError):
            result["history"] = _gap("STOP", "противоречие календарной оценки")
        result["status"] = _severity((status, result["history"]["status"]))
    if result["status"] != "OK":
        result["reason"] = "см. статусы пар и календарных оценок"
    return result


def _display(value):
    ratio = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 55
        return f"{Decimal(ratio.numerator) / ratio.denominator:.2f}".replace(".", ",")


def _panel(final):
    annual = final.get("history", {}).get("comparison_2020", {}).get("pairs", {})
    primary = annual.get("B-M", {})
    if primary.get("status") == "OK":
        r67 = _display(primary["r67"]["excess_bp"])
        r133 = _display(primary["r133"]["excess_bp"])
        answer = f"В 2020 преимущество B над M составило {r67} б.п. в R67 до 30 декабря и {r133} б.п. в R133 за полный год"
    else:
        answer = f'Сопоставление B-M за 2020 год - {primary.get("status", final["status"])}'

    rows = []
    for pair in feed.PAIRS:
        row = annual.get(pair, {})
        whole = final["pairs"].get(pair, {})
        fallback = row.get("status", final["status"])
        amounts = (
            whole.get("excess_bp"),
            row.get("r133", {}).get("excess_bp"),
            row.get("r67_minus_r133_bp"),
            row.get("closing_only", {}).get("excess_bp"),
            row.get("relative_shift_r67_to_r133_bp"),
        )
        rows.append([pair, *(_display(value) if value is not None else fallback for value in amounts)])
    return {
        "title": "Сопоставление относительного роста за 2020 год",
        "answer": answer,
        "columns": [
            "Пара", "R67 до 30.12, б.п.", "R133 за год, б.п.", "R67 минус R133, б.п.",
            "Только закрытия R133, б.п.", "Сдвиг отношения R67 до R133, б.п.",
        ],
        "rows": rows,
        "note": (
            "Эффекты измерены в б.п. отношения множителей от начала окна. Сдвиг отсчитан от отношения R67. "
            "R67 с 12 июня содержит сценарную часть PLAN_CLOSE_3. Полный год R133 относится к продолжению FLAT"
        ),
    }


def study():
    inputs = feed.cases()
    dates = [c["id"] for c in inputs]
    feed.require(
        len(dates) == 13 and dates == sorted(set(dates)) and dates[-1] == feed.FINAL and feed.CUT in dates,
        "сетка снимков",
    )
    cases = {c["id"]: calendar(c) for c in inputs}
    final = cases[feed.FINAL]
    history = final.get("history", {})
    comparison = history.get("comparison_2020", {})
    return {
        "cases": cases,
        "summary": {
            "status": final["status"],
            "r67": {"start": feed.START, "end": feed.FINAL, "last_model_mark": feed.CUT},
            "r133": {key: comparison.get(key) for key in ("start", "end", "scope")},
            "comparison_2020": comparison.get("pairs", {}),
            "sign_reversals_when_using_closings": [
                pair for pair, row in comparison.get("pairs", {}).items() if row["closing_only"]["sign_changed"]
            ],
        },
        "panel": _panel(final),
    }
