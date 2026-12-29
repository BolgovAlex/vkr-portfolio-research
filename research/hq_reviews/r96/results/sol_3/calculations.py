"""Расчеты на принятых проекциях без заполнения неизвестных полей"""

import re
from collections import Counter
from datetime import date
from decimal import Decimal as D, localcontext

from evidence import EVENT_KEY, SOURCES, close_to, number, rational, require


NEE = ("2019", "2019-04-30", "2019-05-31", "CUSIP.65339F101")
MONTH = ("2020", "H-M", "8", "no_rights")
PERIOD = "2019/2021"
PER_EVENT = ("year", "scope", "method")


def _counts(ref):
    return lambda row, key: number(row.get(key), ref, key, parse=int)


def _events(evidence, *aliases):
    return [evidence.table(alias, EVENT_KEY) for alias in aliases]


def _same_keys(left, right, alias):
    require(left.keys() == right.keys(), alias, EVENT_KEY, "Наборы ключей наблюдений различаются")


def coverage(e):
    totals = e.table("gaps", ("year",))
    events, = _events(e, "overlap")
    require(set(totals) == {("2019",), ("2021",)}, "gaps", "year", "Нужны два раздельных годовых старта")
    n = _counts("gaps")
    results = []
    for (year,), row in sorted(totals.items()):
        this = [v for k, v in events.items() if k[0] == year]
        sig, close = n(row, "mark_gaps"), n(row, "close_gaps")
        excluded, remaining = n(row, "gaps_excluded"), n(row, "remaining_keys")
        unsupported, excluded_events = n(row, "unsupported"), n(row, "events_excluded")
        require(sig + close == excluded + remaining and len(this) == remaining == unsupported - excluded_events,
                "gaps", year, "Итог исключения расходится с перечнем")
        require(all(v["date"] > v["first_close"] and v["event"] == "dividends" for v in this),
                "overlap", year, "Ключ вне группы поздних закрытий с дивидендом")
        groups = Counter(v["group"] for v in this)
        require(set(groups) <= {"KEEP", "NEW", "EXIT"}, "overlap", year, "Неизвестный класс состава")
        results.append({
            "period": year, "price_checks": n(row, "full_keys"), "signal_gaps": sig, "close_gaps": close,
            "price_gaps": sig + close, "excluded": excluded, "remaining": remaining,
            "event_conditions_missing": unsupported, "events_excluded": excluded_events,
            "dated_rights_overlap": len(this), "kept": groups["KEEP"], "new": groups["NEW"], "exit": groups["EXIT"],
            "positions_unknown": sum(v["actual_position"] == "UNKNOWN" for v in this),
            "inputs": f"{SOURCES['gaps']} year={year} + {SOURCES['overlap']} year={year}",
        })
    require(sum(r["remaining"] for r in results) == len(events), "overlap", "year", "Лишний год в перечне")
    totals = dict(period=PERIOD, **{
        k: sum(r[k] for r in results) for k in results[0] if k not in ("period", "inputs")
    })
    totals["inputs"] = f"{SOURCES['gaps']} + {SOURCES['overlap']}; суммы двух отдельных стартов"
    return [*results, totals]


def right_price_overlap(e):
    original, prior, prices, rights = _events(e, "overlap", "priority", "joint", "cases")
    for alias, table in zip(("priority", "joint", "cases"), (prior, prices, rights), strict=True):
        _same_keys(original, table, alias)

    cta = set()
    rate = set()
    basis = Counter()
    for key, row in rights.items():
        status = row["basis"]
        basis[status] += 1
        nominal = number(row["model_rate_usd"], "cases", key, optional=True)
        quote = prices[key]["cta_cents"]
        require(quote == row["cta_cents"], "joint", key, "Сопоставление CTA расходится с карточкой права")
        if quote:
            require(quote == prices[key]["candidate_cents"], "joint", key, "Ориентир CTA расходится с кандидатом")
            cta.add(key)
        if nominal is not None:
            require(nominal > 0 and status in ("R86", "SUPPLEMENT"), "cases", key, "Недопустимый статус ставки")
            rate.add(key)
        else:
            require(status in ("NO_USD_ROW", "ABSENT"), "cases", key, "Нет ставки в условно оцененной записи")

    checks = e.table("prices", ("group", "status"))
    matched_counts = [number(checks[k]["n"], "prices", k, parse=int)
                      for k in (("PRIORITY", "EXACT"), ("PRIORITY", "STOP"), ("PRIORITY", "UNKNOWN"))]
    require(len(cta) == matched_counts[0] and sum(matched_counts) == len(original),
            "prices", "PRIORITY", "Покрытие CTA расходится с построчным сопоставлением")
    outside = sum(row["price_status"] == "CASH_ONLY" and row["event_status"] == "payment_outside_development"
                  for row in prior.values())
    require(outside == basis["R86"], "priority", "CASH_ONLY", "Число ранее известных ставок расходится")
    next_paid = [v for k, v in rights.items() if k in rate and v["next_signal"] != "NO_DECISION"]
    require(all(v["next_signal"] for v in next_paid), "cases", "next_signal", "У срока нет даты решения")
    return [{
        "period": PERIOD, "keys": len(original), "cta_matched": len(cta), "cta_stop": matched_counts[1],
        "conditional_rate": len(rate), "both": len(cta & rate), "only_rate": len(rate - cta),
        "only_cta": len(cta - rate), "neither": len(original.keys() - (cta | rate)),
        "rate_carried_outside": outside, "rate_added": basis["SUPPLEMENT"],
        "rate_without_units": basis["NO_USD_ROW"], "rate_record_absent": basis["ABSENT"],
        "unscaled_match": sum(v["unscaled_check"] == "MATCH" for v in prices.values()),
        "scaled_match": sum(v["scale_check"] == "MATCH" for v in prices.values()),
        "cta_scaled_conflicts": sum(prices[k]["scale_check"] == "CONFLICT" for k in cta),
        "no_later_signal_in_window": len(rate) - len(next_paid),
        "next_signal_known": len(next_paid),
        "next_signal_zero": sum(number(v["available_usd"], "cases", v["date"]) == 0 for v in next_paid),
        "inputs": " + ".join(SOURCES[a] for a in ("overlap", "priority", "prices", "joint", "cases")),
        "key": "год старта, сигнал, дата, выпуск; CTA PRIORITY",
    }]


def open_events(e):
    prior, joint, cases = _events(e, "priority", "joint", "cases")
    _same_keys(cases, prior, "priority")
    _same_keys(cases, joint, "joint")
    records = []
    for key, row in sorted(cases.items()):
        if row["model_rate_usd"]:
            continue
        a, b = prior[key], joint[key]
        require(row["basis"] in ("NO_USD_ROW", "ABSENT") and not row["cta_cents"] and not row["available_usd"],
                "cases", key, "Разметка неизвестного права или срока расходится")
        require(a["candidate_cents"] == b["candidate_cents"], "priority", key, "Несовместимые кандидаты цены")
        records.append({
            **dict(zip(EVENT_KEY, key, strict=True)), "symbol": row["symbol"],
            "candidate_close_usd": number(a["candidate_cents"], "priority", key) / 100,
            "other_phase_usd": (number(a["other_phase_cents"], "priority", key) / 100
                                if a["other_phase_cents"] else ""),
            "r88_basis": row["basis"], "secondary_rate_candidate": number(b["secondary_usd"], "joint", key),
            "scaled_rate_candidate": number(b["scaled_usd"], "joint", key),
            "nominal_usd_per_share": "UNKNOWN", "official_close_usd": "UNKNOWN",
            "paid_close": "UNKNOWN", "available_at": "UNKNOWN", "next_signal": row["next_signal"],
            "missing_nominal_evidence": ("Подтверждение валюты и суммы на акцию того времени"
                                         if row["basis"] == "NO_USD_ROW"
                                         else "Запись события по выпуску и дате с номиналом"),
            "source_paths": " + ".join(SOURCES[x] for x in ("priority", "joint", "cases")),
        })
    return records


def masked_errors(e):
    result = []
    for method in ("PREV", "MEAN5", "MED5", "PEERS"):
        k = ("BOTH", "FOUR", "ALL", method)
        raw = e.row("masked", ("year", "sample", "group", "method"), k)
        n = _counts("masked")
        result.append({
            "sample": "MASK_FOUR", "method": method, "n": n(raw, "n"), "dates": n(raw, "dates"),
            "before_bp": number(raw["mae_bp"], "masked", k), "after_bp": "",
            "source_path": SOURCES["masked"], "source_key": "/".join(k) + "/mae_bp",
            "comparison_key": "",
        })
    for method in ("PREV", "PEERS"):
        k = ("BOTH", "PAIR", "EVENT", method)
        raw = e.row("masked", ("year", "sample", "group", "method"), k)
        c = ("BOTH", "PAIR", method)
        corrected = e.row("correction", PER_EVENT, c)
        n, m = _counts("masked"), _counts("correction")
        require(all(n(raw, f) == m(corrected, f) for f in ("n", "dates")),
                "correction", c, "Смена знаменателя при сравнении до и после")
        before = number(corrected["before_bp"], "correction", c)
        close_to(before, number(raw["mae_bp"], "masked", k), D("0.0000005"), "correction", c)
        result.append({
            "sample": "MASK_EVENT", "method": method, "n": m(corrected, "n"), "dates": m(corrected, "dates"),
            "before_bp": before, "after_bp": number(corrected["after_bp"], "correction", c),
            "source_path": SOURCES["correction"], "source_key": "/".join(c) + "/before_bp,after_bp",
            "comparison_key": SOURCES["masked"] + " " + "/".join(k),
        })
    for sample in ("MASK_FOUR", "MASK_EVENT"):
        require(len({(v["n"], v["dates"]) for v in result if v["sample"] == sample}) == 1,
                "masked", sample, "Сравниваемые методы охватывают разные ключи")
    return result


def cta_errors(e):
    chapter = e.text("chapter88")
    pattern = (r"На семи спорных датах с ориентиром CTA[^.\n]*с ([\d,]+) до ([\d,]+) б\.п\. "
               r"Поправка на движение других бумаг в тех же семи случаях дала снижение с ([\d,]+) до ([\d,]+)")
    m = re.search(pattern, chapter)
    require(m is not None, "chapter88", "Почему по NEE меняется знак",
            "Нет принятой пары средних для CTA", "UNKNOWN")
    quotes, = _events(e, "joint")
    cta = [key for key, row in quotes.items() if row["cta_cents"]]
    require(len(cta) == 7 and len({key[2] for key in cta}) == 7 and {key[0] for key in cta} == {"2019"},
            "joint", "cta_cents", "Набор дат расходится с принятым сравнением CTA")
    digits = [D(v.replace(",", ".")) for v in m.groups()]
    return [{
        "sample": "CTA_EVENT", "method": method, "n": len(cta), "dates": len({k[2] for k in cta}),
        "issues": len({k[3] for k in cta}), "before_bp": digits[i], "after_bp": digits[i + 1],
        "source_path": SOURCES["chapter88"],
        "source_key": "Почему по NEE меняется знак / На семи спорных датах с ориентиром CTA",
        "comparison_key": SOURCES["joint"] + " CTA-совпадения по cta_cents",
    } for i, method in ((0, "PREV"), (2, "PEERS"))]


def nee_arithmetic(e):
    p, j, c = [e.row(a, EVENT_KEY, NEE) for a in ("priority", "joint", "cases")]
    require(c["symbol"] == j["symbol"] == "NEE" and c["basis"] == "SUPPLEMENT",
            "cases", NEE, "Изменились выпуск или основание условной ставки")
    mark = number(j["candidate_cents"], "joint", NEE) / 100
    cta = number(c["cta_cents"], "cases", NEE) / 100
    require(mark == cta == number(j["cta_cents"], "joint", NEE) / 100,
            "joint", NEE, "Пример требует совпадающего ориентира CTA")
    previous = number(p["prev_cents"], "priority", NEE) / 100
    rate = number(c["model_rate_usd"], "cases", NEE)
    second = number(j["secondary_usd"], "joint", NEE)
    shares = 100
    right = shares * rate
    stock_change = shares * (mark - previous)
    change = stock_change + right
    other = stock_change + shares * second
    for observed, alias, raw, field in (
        (stock_change, "joint", j, "stock_change_usd"), (change, "cases", c, "marked_change_usd"),
        (other, "joint", j, "change_secondary_usd"),
    ):
        require(observed == number(raw[field], alias, NEE), alias, NEE, f"Нарушена сверка {field}")
    event, pay, usable = (date.fromisoformat(c[k]) for k in ("date", "paid_close", "available_open"))
    require(event < pay < usable and c["next_signal"] == c["date"],
            "cases", NEE, "Неверная последовательность для модельного срока")
    at_signal = number(c["available_usd"], "cases", NEE)
    require(at_signal == 0, "cases", NEE, "Доступно раньше модельного открытия")
    return [{
        "key": "NEE_100", "event_date": event.isoformat(), "paid_close": pay.isoformat(),
        "available_open": usable.isoformat(), "security_id": c["security_id"], "signal_before": c["signal"],
        "next_signal": c["next_signal"], "shares": shares, "previous_close_usd": previous,
        "event_close_usd": mark, "previous_position_usd": shares * previous, "event_position_usd": shares * mark,
        "stock_change_usd": stock_change, "break_even_rate_usd": previous - mark,
        "rate_usd": rate, "right_usd": right, "event_stock_and_right_usd": shares * mark + right,
        "value_change_usd": change, "secondary_candidate_rate_usd": second, "secondary_right_usd": shares * second,
        "secondary_value_change_usd": other, "available_at_signal_usd": at_signal,
        "available_at_model_open_usd": right, "actually_available_usd": "UNKNOWN",
        "source_paths": " + ".join(SOURCES[k] for k in ("priority", "joint", "cases")),
        "source_key": "/".join(NEE), "assumed_quantity": "100 акций до и после события, без сделки",
    }]


def timeline(nee):
    r, = nee
    return [
        {"phase": "PRIOR_CLOSE", "date": "", "position_usd": r["previous_position_usd"], "right_usd": 0,
         "payment_this_phase_usd": 0, "available_from_event_usd": 0, "status": "CONDITIONAL",
         "note": "Предыдущая известная цена, дата в проекции не указана"},
        {"phase": "RIGHT_AT_CLOSE", "date": r["event_date"], "position_usd": r["event_position_usd"],
         "right_usd": r["right_usd"], "payment_this_phase_usd": 0,
         "available_from_event_usd": r["available_at_signal_usd"], "status": "CONDITIONAL",
         "note": "Право при указанном входящем количестве, ноль средств на сигнале"},
        {"phase": "PLANNED_PAYMENT_CLOSE", "date": r["paid_close"], "position_usd": "",
         "right_usd": 0, "payment_this_phase_usd": r["right_usd"], "available_from_event_usd": 0,
         "status": "CONDITIONAL", "note": "Плановое погашение на закрытии в модели"},
        {"phase": "MODEL_OPEN", "date": r["available_open"], "position_usd": "", "right_usd": 0,
         "payment_this_phase_usd": 0, "available_from_event_usd": r["available_at_model_open_usd"],
         "status": "CONDITIONAL", "note": "Первое модельное открытие с доступными деньгами"},
        {"phase": "BROKER_RECORD", "date": "UNKNOWN", "position_usd": "", "right_usd": "UNKNOWN",
         "payment_this_phase_usd": "UNKNOWN", "available_from_event_usd": "UNKNOWN",
         "status": "UNKNOWN", "note": "Нужна запись зачисления и расходуемости на исследуемом счете"},
    ]


def _bp(q, divisor=1):
    with localcontext() as ctx:
        ctx.prec = 65
        return (D(q.numerator) / D(q.denominator)).ln() * 10000 / divisor


def archive_example(e):
    keys = ("year", "pair", "month", "mode")
    flip = e.row("flips", keys, MONTH)
    edge = e.row("transfers", keys, MONTH)
    year, pair = MONTH[:2]
    annual = e.row("annual", ("year", "pair"), (year, pair))
    official = e.row("archive_common", ("year", "pair"), (year, pair))

    require(annual["status"] == edge["status"] == "OK" and
            tuple(flip[f] for f in ("start", "end")) == tuple(edge[f] for f in ("start", "end")),
            "transfers", MONTH, "Несогласованные статусы или даты архивного примера")
    f, a = (rational(flip[field], "flips", MONTH) for field in ("full_q", "alternative_q"))
    start, end = (rational(edge[field], "transfers", MONTH) for field in ("start_effect_q", "end_effect_q"))
    correction = a / f
    require(f < 1 < a and correction == start * end == rational(edge["shift_q"], "transfers", MONTH),
            "transfers", MONTH, "Не сходятся знак или точные множители переноса")
    full_year, alt_year = (rational(annual[f"{key}_annual_ratio_q"], "annual", (year, pair))
                           for key in ("full", "no_rights"))
    log_month = (_bp(f), _bp(a), _bp(correction))
    for value, field in zip(log_month, ("full_bp", "alternative_bp", "shift_bp"), strict=True):
        close_to(value, number(flip[field], "flips", MONTH), D("0.000000000000001"), "flips", MONTH)
    close_to(_bp(full_year, 12), number(official["mean_bp"], "archive_common", pair),
             D("0.000000000001"), "archive_common", pair)
    return [{
        "year": year, "pair": pair, "month": MONTH[2], "start": flip["start"], "end": flip["end"],
        "year_start": "2019-12-31", "year_end": "2020-12-31",
        "full_month_q": f, "no_rights_month_q": a, "month_shift_q": correction,
        "full_month_bp": log_month[0], "no_rights_month_bp": log_month[1], "month_shift_bp": log_month[2],
        "start_effect_q": start, "end_effect_q": end, "start_effect_bp": _bp(start), "end_effect_bp": _bp(end),
        "full_year_q": full_year, "no_rights_year_q": alt_year, "year_shift_q": alt_year / full_year,
        "full_year_mean_bp": _bp(full_year, 12), "no_rights_year_mean_bp": _bp(alt_year, 12),
        "year_shift_sum_bp": _bp(alt_year / full_year), "year_shift_mean_bp": _bp(alt_year / full_year, 12),
        "inputs": " + ".join(SOURCES[k] for k in ("flips", "transfers", "annual", "archive_common")),
        "source_key": "/".join(MONTH),
    }]
