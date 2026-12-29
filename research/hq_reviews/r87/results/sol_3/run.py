"""Выпуск таблиц Sol 3 по разрешенным проекциям R87."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import (KEY, MATCH, CONFLICT, OUTSIDE, UNKNOWN, InvalidInput, analyze_event, numeric,
                   require, row_key)


BASE = "02c751ef5fe7051a118a6eb96872096a91879f84"
R86 = Path("research/hq_reviews/r86")
R87 = Path("research/hq_reviews/r87")
YEARS = ("2019", "2021")


def versions(root):
    manifest = R87 / "sol_3.sha256"
    files = {}
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        path = root / name
        require(path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _read(root, name):
    with (root / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def index(rows, name):
    found = {}
    for row in rows:
        key = row_key(row)
        require(key not in found, (name, *key), "DUPLICATE_KEY")
        found[key] = row
    return found


def same_keys(first, second, name):
    difference = first.keys() ^ second.keys()
    if difference:
        raise InvalidInput("/".join((name, *min(difference))), "KEY_SET_MISMATCH")


def load(root):
    keys = index(_read(root, R87 / "keys.csv"), "r87/keys")
    links = index(_read(root, R87 / "shared/links.csv"), "r87/links")
    focus = index(_read(root, R86 / "acceptance/output/priority.csv"), "r86/priority")
    events = index(_read(root, R87 / "shared/events.csv"), "r87/events")
    old = _read(root, R86 / "shared/recovery.csv")
    old_closes = index((row for row in old if row["kind"] == "CLOSE" and row["focus"] == "1"), "r86/close")
    old_events = index((row for row in old if row["kind"] == "dividends" and row["focus"] == "1"), "r86/event")
    pinned_focus = {k: row for k, row in keys.items() if row["focus"] == "1"}

    same_keys(keys, links, "r87/links")
    same_keys(focus, pinned_focus, "r87/priority_keys")
    same_keys(focus, events, "r87/events")
    same_keys(focus, old_closes, "r86/close")
    same_keys(focus, old_events, "r86/event")
    require((len(keys), len(focus), len({(k[0], k[2]) for k in focus})) == (307, 20, 19),
            "inputs", "UNEXPECTED_PINNED_COUNTS")
    require(all(key[0] in YEARS for key in focus), "inputs", "WRONG_START")
    for key, event in old_events.items():
        prior = focus[key]
        require(prior["event_status"] == event["source_status"]
                and numeric(prior["rate_usd"], "/".join(key)) == numeric(event["rate_usd"], "/".join(key)),
                key, "R86_EVENT_PROVENANCE_MISMATCH")
        require(prior["conditional_cents"] == old_closes[key]["conditional_cents"]
                and prior["price_status"] == old_closes[key]["result"], key, "R86_CLOSE_PROVENANCE_MISMATCH")
    return events, links, old_closes, old_events


def compute(events, links, old_closes, old_events):
    issuers = defaultdict(set)
    for link in links.values():
        if link["status"] == "SIGNAL_ONLY" and link["symbol"]:
            issuers[link["year"], link["date"], link["symbol"]].add(link["security_id"])

    rows = []
    for key, event in sorted(events.items()):
        group = (event["year"], event["date"], event["symbol"])
        unique_symbol = len(issuers[group]) <= 1
        row = analyze_event(event, links[key], old_closes[key], unique_symbol=unique_symbol)
        r86 = old_events[key]
        row.update(
            r86_event_status=r86["source_status"], r86_event_result=r86["result"],
            r86_rate_usd=numeric(r86["rate_usd"], "/".join(key)),
        )
        rows.append(row)
    return rows


def _display(value, places=12):
    if not isinstance(value, Fraction):
        return value
    with localcontext() as ctx:
        ctx.prec = max(80, len(str(abs(value.numerator))) + places + 2)
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}"


def _ratio(value):
    return "" if value is None else f"{value.numerator}/{value.denominator}"


def interval_row(row):
    interval, scale = row["interval"], row["scale"]
    contains = interval.contains(scale) if row["scale_value_check"] == MATCH else None
    return {
        **{name: row[name] for name in KEY},
        "symbol": row["symbol"], "scale": scale, "scale_as_projected": row["scale_as_projected"],
        "provider_unscaled_usd": row["provider_unscaled_usd"], "reference_usd": row["reference_usd"],
        "tolerance_usd": row["tolerance_usd"], "interval_status": interval.state,
        "lower_exact": _ratio(interval.lower), "upper_exact": _ratio(interval.upper),
        "lower_display": interval.lower, "upper_display": interval.upper,
        "lower_included": None if interval.lower_included is None else int(interval.lower_included),
        "upper_included": 1 if interval.upper is not None else None,
        "frozen_scale_inside": None if contains is None else int(contains), "scale_check": row["scale_check"],
    }


def sensitivity_row(row):
    def hundred(name):
        amount = row[name]
        return amount * 100 if amount is not None else None

    return {
        **{name: row[name] for name in KEY},
        "symbol": row["symbol"], "scenario_shares": 100,
        "provider_unscaled_right_usd": hundred("provider_unscaled_usd"),
        "provider_scaled_right_usd": hundred("provider_scaled_usd"),
        "reference_right_usd": hundred("reference_usd"),
        "unscaled_minus_reference_right_usd": hundred("unscaled_minus_reference_usd"),
        "scaled_minus_reference_right_usd": hundred("scaled_minus_reference_usd"),
        "scale_check": row["scale_check"], "payment_scope": row["payment_scope"],
        "actual_position": UNKNOWN, "actual_receipt_usd": UNKNOWN, "actual_cash_availability": UNKNOWN,
    }


def evidence_row(row):
    needs_scale = row["scale_check"] != MATCH
    scope = row["payment_scope"]
    needs_due = scope in (UNKNOWN, CONFLICT)
    window = {"IN_WINDOW": "BY_KNOWN_PLAN", OUTSIDE: "OUTSIDE_WINDOW"}.get(scope, UNKNOWN)
    return {
        **{name: row[name] for name in KEY},
        "symbol": row["symbol"], "projection_status": row["projection_status"],
        "observed_blockers": row["observed_blockers"],
        "identity_witness": "EVENT_DATE_CUSIP_CLASS_AND_SYMBOL",
        "scale_witness": "VENDOR_EVENT_AMOUNT_BASIS_AND_NOMINAL_PER_SHARE_RATE" if needs_scale else "",
        "payment_witness": "DATED_PAYMENT_TERM" if needs_due else "",
        "payment_scope": row["payment_scope"],
        "within_window_rule": window,
        "exact_receipt_date": UNKNOWN, "actual_cash_availability": UNKNOWN,
    }


def statistics(rows):
    scope = Counter(row["payment_scope"] for row in rows)
    checks = Counter(row["scale_check"] for row in rows)
    blockers = Counter(item for row in rows for item in row["observed_blockers"].split("|") if item)
    lags = [row["payment_lag_days"] for row in rows if row["payment_lag_days"] is not None]
    intersections = Counter(f"{row['scale_check']}|{row['payment_scope']}" for row in rows)
    applicable = [row for row in rows if row["scaled_minus_reference_usd"] is not None]
    biggest = max(applicable, key=lambda row: abs(row["scaled_minus_reference_usd"])) if applicable else None
    return {
        "n": len(rows), "dates": len({(r["year"], r["date"]) for r in rows}),
        "unscaled_check": dict(Counter(r["unscaled_check"] for r in rows)),
        "scaled_check": dict(checks), "payment_scope": dict(scope), "scale_by_payment_scope": dict(intersections),
        "lag_in_window": {"n": len(lags), "min_days": min(lags, default=UNKNOWN),
                          "max_days": max(lags, default=UNKNOWN)},
        "reference_sources": dict(Counter(r["reference_source"] for r in rows)),
        "reference_tiers": dict(Counter(r["reference_tier"] for r in rows)),
        "unique_event_rows": sum(r["event_count_check"] == MATCH for r in rows),
        "primary_terms_absent": sum(r["primary_terms_presence"] == "ABSENT" for r in rows),
        "valid_signal_links": sum(r["signal_link_check"] == MATCH for r in rows),
        "valid_currency": sum(r["currency_check"] == MATCH for r in rows),
        "present_source_hashes": sum(r["source_hash_check"] == MATCH for r in rows),
        "unit_quantity_factor": sum(r["quantity_factor_check"] == MATCH for r in rows),
        "non_failed_prior_basis_flag": sum(r["prior_basis_flag_check"] == MATCH for r in rows),
        "projected_status": dict(Counter(r["projection_status"] for r in rows)),
        "r86_event_status": dict(Counter(r["r86_event_status"] for r in rows)),
        "observed_blockers": dict(blockers),
        "missing_event_identity": sum(r["event_date_identity"] == UNKNOWN for r in rows),
        "scale_witness_keys": sum(r["scale_check"] != MATCH for r in rows),
        "scale_witness_securities": len({r["security_id"] for r in rows if r["scale_check"] != MATCH}),
        "identity_witness_securities": len({r["security_id"] for r in rows}),
        "max_scaled_error": {
            **{name: biggest[name] for name in KEY},
            "symbol": biggest["symbol"],
            "per_share_usd": _display(abs(biggest["scaled_minus_reference_usd"])),
            "per_100_shares_usd": _display(abs(biggest["scaled_minus_reference_usd"]) * 100),
        } if biggest else UNKNOWN,
    }


def _human(value, digits=6):
    return str(_display(value, digits)).replace(".", ",")


def chapter(rows, by_year):
    total = by_year["ALL"]
    nee = next(r for r in rows if r["date"] == "2019-02-27" and r["symbol"] == "NEE")
    wmt = next(r for r in rows if r["date"] == "2021-12-09" and r["symbol"] == "WMT")
    dte = next(r for r in rows if r["date"] == "2019-12-13" and r["symbol"] == "DTE")
    limits = nee["interval"]
    text = [
        "## Какие условия дивиденда блокируют сравнение",
        "",
        f"На {total['n']} приоритетных ключах двух стартов США за 2019 и 2021 годы сверили сумму и срок дивиденда "
        "по раздельным проекциям. Якорная привязка на сигнале и запись поставщика единственны на каждом ключе. "
        "Валюта USD, наличие хеша источника и единичный множитель количества установлены для всех 20. "
        "В выдаче 20 независимых ставок, из них 17 с обозначением согласия вторичных источников и 3 с обозначением "
        "биржевого API. Строк первичных условий в проекции нет. Тождество выпуска и класса на самой дате события "
        "остается неизвестным. [События](../../../shared/events.csv) и [привязки](../../../shared/links.csv)",
        "",
        "Обозначим сумму поставщика до пересчета за $p$, опорную ставку за $r$, зафиксированный масштаб за $s$. "
        "Денежный критерий сравнивает $|ps-r|$ с $\\tau=\\max(0{,}00051,0{,}0005r)$ в USD на акцию. "
        "При $p>0$ допустимые положительные масштабы лежат в замкнутом отрезке "
        "$[(r-\\tau)/p,(r+\\tau)/p]$ с ограничением $s>0$. "
        "Границы описывают совместимость двух сумм при данном допуске. [Точные интервалы](intervals.csv)",
        "",
        "| Год | Ключей | Совпало до масштаба | Совпало после масштаба | Конфликт суммы | Срок в году | Срок вне года |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for y in (*YEARS, "ALL"):
        stats = by_year[y]
        year = "Оба года" if y == "ALL" else y
        text.append(
            f"| {year} | {stats['n']} | {stats['unscaled_check'].get(MATCH, 0)} "
            f"| {stats['scaled_check'].get(MATCH, 0)} | {stats['scaled_check'].get(CONFLICT, 0)} "
            f"| {stats['payment_scope'].get('IN_WINDOW', 0)} | {stats['payment_scope'].get(OUTSIDE, 0)} |"
        )
    text += [
        "",
        "На 15 ключах наблюдается конфликт суммы при сроке внутри года. Еще один конфликт суммы совпал "
        f"со сроком вне года по {dte['symbol']} на {dte['date']}. "
        "У четырех остальных ключей со сроком вне года сумма согласуется в пределах допуска. "
        f"Лаг можно измерить на {total['lag_in_window']['n']} ключах, от "
        f"{total['lag_in_window']['min_days']} до {total['lag_in_window']['max_days']} календарных дней. "
        "Полная причина исходного отказа S04 по проекции остается UNKNOWN. [Компоненты проверки](components.csv)",
        "",
        f"{nee['date']} по {nee['symbol']} поставщик и опорная запись дают по "
        f"{_human(nee['reference_usd'])} USD на акцию. Денежному критерию соответствует масштаб "
        f"от {_human(limits.lower, 9)} до {_human(limits.upper, 9)}. Зафиксированное значение "
        f"{_human(nee['scale'], 9)} дает {_human(nee['provider_scaled_usd'])} USD на акцию. "
        f"На условные 100 акций две оценки права составляют {_human(nee['provider_scaled_usd'] * 100, 2)} "
        f"и {_human(nee['reference_usd'] * 100, 2)} USD. Случай {wmt['symbol']} на {wmt['date']} "
        f"дает обратное изменение проверки, от конфликта до масштаба к совпадению после. "
        f"Пересчет {_human(wmt['provider_unscaled_usd'])} USD дает {_human(wmt['provider_scaled_usd'])} "
        f"USD при опорной ставке {_human(wmt['reference_usd'])} USD. Его платежный срок вне года",
        "",
        f"Для датированной привязки нужна связь события с выпуском и классом по всем {total['n']} ключам. "
        f"Для {total['scale_witness_keys']} ключей у {total['scale_witness_securities']} выпусков "
        "нужны единицы суммы поставщика на дату события и опорная ставка в номинальных USD на акцию. "
        "Пять сроков вне года сохраняются с признаком OUTSIDE. Фактическое зачисление, размер позиции "
        "и расходуемость остаются UNKNOWN. [Примеры на 100 акций](sensitivity.csv) и [очередь условий](evidence_queue.csv)",
    ]
    return "\n".join(text) + "\n"


def _write_csv(target, filename, rows):
    rows = sorted(rows, key=row_key)
    with (target / filename).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: _display(value) for name, value in row.items()})


def _write_json(target, name, report):
    (target / name).write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                         indent=2) + "\n", encoding="utf-8")


def run(root, target):
    inputs = versions(root)
    rows = compute(*load(root))
    result = {year: statistics([row for row in rows if year == "ALL" or row["year"] == year])
              for year in (*YEARS, "ALL")}
    text = chapter(rows, result)
    target.mkdir()
    _write_csv(target, "components.csv", [{k: v for k, v in row.items() if k != "interval"} for row in rows])
    _write_csv(target, "intervals.csv", [interval_row(row) for row in rows])
    _write_csv(target, "sensitivity.csv", [sensitivity_row(row) for row in rows])
    _write_csv(target, "evidence_queue.csv", [evidence_row(row) for row in rows])
    _write_json(target, "summary.json", {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_DEVELOPMENT_EVENT_PROJECTIONS",
        "results": result, "full_s04_cause": UNKNOWN, "actual_payment_date": UNKNOWN,
        "actual_cash_availability": UNKNOWN,
    })
    _write_json(target, "input_versions.json", inputs)
    (target / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except InvalidInput as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": "STOP", "base_commit": BASE, "issues": [exc.issue]})
        raise SystemExit(str(exc)) from None
