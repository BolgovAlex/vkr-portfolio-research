"""Декомпозиция соседних архивных наборов по выданным агрегатам."""

from datetime import date

YEARS = (25, 35, 40, 50)
GROUPS = ("exit", "lost_p", "lost_h", "kept")
TERMINAL_MONTH = "2021-11"
GROUP_FIELDS = tuple(field for group in GROUPS for field in (group, f"{group}_no_close"))
PAIR_FIELDS = (*GROUP_FIELDS, "incoming")


def _count(name, value):
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"STOP недопустимый счетчик {name}")
    return int(value)


def _month_index(value):
    day = date.fromisoformat(value + "-01")
    return day.year * 12 + day.month - 1


def _month_name(index):
    year, month = divmod(index, 12)
    return f"{year:04d}-{month + 1:02d}"


def read_flows(input_rows):
    known = {}
    previous = None
    expected_h60 = None
    for raw in input_rows:
        day = date.fromisoformat(raw["signal"])
        month = day.isoformat()[:7]
        index = _month_index(month)
        if previous is not None and index != previous + 1:
            raise ValueError(f"STOP повторная или пропущенная известная дата {raw['signal']}")
        previous = index
        base = {name: _count(name, raw[name]) for name in ("h60", "no_close", "exits")}
        if max(base["no_close"], base["exits"]) > base["h60"]:
            raise ValueError(f"STOP наблюдения превышают исходный H60 {day}")
        if expected_h60 is not None and expected_h60 != base["h60"]:
            raise ValueError(f"STOP тождество с новым H60 расходится на переходе к {day}")
        transition: dict[str, int | None]
        if month == TERMINAL_MONTH:
            if any(raw[name] != "" for name in PAIR_FIELDS):
                raise ValueError("STOP на последней дате нет следующего решения")
            transition = dict.fromkeys(PAIR_FIELDS)
        else:
            counts = {name: _count(name, raw[name]) for name in PAIR_FIELDS}
            if (sum(counts[name] for name in GROUPS) != base["h60"]
                    or sum(counts[f"{name}_no_close"] for name in GROUPS) != base["no_close"]
                    or any(counts[f"{name}_no_close"] > counts[name] for name in GROUPS)):
                raise ValueError(f"STOP неполное или пересекающееся разбиение событий {day}")
            expected_h60 = counts["kept"] + counts["incoming"]
            transition = {**counts}
        known[month] = {"signal_month": month, "signal": day.isoformat(), **base, **transition}
    if not known or next(reversed(known)) != TERMINAL_MONTH:
        raise ValueError("STOP нет последней известной даты")
    if min(known) < "1971-12":
        raise ValueError("STOP известная дата до начала общего окна")
    return known


def comparison_axis(known):
    output = []
    first = _month_index("1971-12")
    for index in range(first, first + 600):
        month = _month_name(index)
        scope = known.get(month)
        row = {
            "signal_month": month, "signal": scope["signal"] if scope else None,
            "return_month": _month_name(index + 1),
            "h60": scope["h60"] if scope else None, "no_close": scope["no_close"] if scope else None,
            "exits": scope["exits"] if scope else None,
        }
        for group in GROUPS:
            row[group] = scope[group] if scope else None
            row[f"{group}_no_close"] = scope[f"{group}_no_close"] if scope else None
            row[f"{group}_with_close"] = (
                scope[group] - scope[f"{group}_no_close"] if scope and scope[group] is not None else None
            )
        row.update(
            lost_with_close=None, lost_no_close=None, incoming=None,
            next_h60=None, net_change=None, price_gaps_cover_old_losses=None,
            price_gaps_identify_retained_old_set=None, price_gaps_recover_whole_next_set=None,
        )
        if scope is None:
            row["status"] = "UNKNOWN"
        elif month == TERMINAL_MONTH:
            row["status"] = "NO_NEXT_DECISION"
        else:
            with_close = sum(row[f"{group}_with_close"] for group in GROUPS[:-1])
            no_close = sum(row[f"{group}_no_close"] for group in GROUPS[:-1])
            exact_old = with_close == 0 and row["kept_no_close"] == 0
            next_h60 = row["kept"] + scope["incoming"]
            row.update(
                lost_with_close=with_close, lost_no_close=no_close,
                incoming=scope["incoming"],
                next_h60=next_h60, net_change=next_h60 - row["h60"],
                price_gaps_cover_old_losses=int(with_close == 0),
                price_gaps_identify_retained_old_set=int(exact_old),
                price_gaps_recover_whole_next_set=int(exact_old and scope["incoming"] == 0),
                status="KNOWN_PAIR",
            )
        output.append(row)
    return output


def _total(rows, field):
    return sum(row[field] for row in rows)


def _first_counterexample(known, field):
    for row in known:
        if not row[field]:
            return {
                "signal": row["signal"], "h60": row["h60"], "no_close": row["no_close"],
                "exit_with_close": row["exit_with_close"], "exit_no_close": row["exit_no_close"],
                "lost_p_with_close": row["lost_p_with_close"],
                "lost_h_with_close": row["lost_h_with_close"], "kept_no_close": row["kept_no_close"],
                "incoming": row["incoming"], "next_h60": row["next_h60"],
            }
    return None


def window_outputs(months):
    summaries, causes, counterexamples = [], [], []
    for years in YEARS:
        window = months[-12 * years:]
        pairs = [row for row in window if row["status"] == "KNOWN_PAIR"]
        terminal = window[-1]
        example = _first_counterexample(pairs, "price_gaps_cover_old_losses")
        whole = _first_counterexample(pairs, "price_gaps_recover_whole_next_set")
        summaries.append({
            "years": years, "first_signal_month": window[0]["signal_month"], "last_signal_month": TERMINAL_MONTH,
            "decision_months": len(window), "known_h60_months": len(pairs) + 1,
            "possible_pairs": len(window) - 1, "known_pairs": len(pairs),
            "unknown_pairs": len(window) - 1 - len(pairs),
            "h60_pair_denominator": _total(pairs, "h60"), "paired_end_mark_missing": _total(pairs, "no_close"),
            "h60_include_terminal": _total(pairs, "h60") + terminal["h60"],
            "end_mark_missing_include_terminal": _total(pairs, "no_close") + terminal["no_close"],
            "lost_with_end_mark": _total(pairs, "lost_with_close"), "lost_without_end_mark": _total(pairs, "lost_no_close"),
            "kept_without_end_mark": _total(pairs, "kept_no_close"),
            "incoming": _total(pairs, "incoming"), "next_h60_sum": _total(pairs, "next_h60"),
            "h60_net_change": _total(pairs, "net_change"),
            "months_gaps_cover_old_losses": _total(pairs, "price_gaps_cover_old_losses"),
            "months_gaps_identify_retained_old_set": _total(pairs, "price_gaps_identify_retained_old_set"),
            "months_gaps_recover_whole_next_set": _total(pairs, "price_gaps_recover_whole_next_set"),
            "first_loss_with_end_mark": example["signal"] if example else None,
            "first_whole_set_counterexample": whole["signal"] if whole else None,
            "wide_market_account_years": 0, "market_execution_status": "UNKNOWN",
        })
        for group in GROUPS:
            causes.append({
                "years": years, "group": group, "known_pairs": len(pairs), "observations": _total(pairs, group),
                "known_end_mark": _total(pairs, f"{group}_with_close"),
                "missing_end_mark": _total(pairs, f"{group}_no_close"),
            })
        for question, case in (
            ("ALL_OLD_LOSSES_FLAGGED", example),
            ("EXACT_RETAINED_OLD_SET", _first_counterexample(pairs, "price_gaps_identify_retained_old_set")),
            ("WHOLE_NEXT_SET", whole),
        ):
            if case is not None:
                counterexamples.append({"years": years, "criterion": question, **case})
    return summaries, causes, counterexamples
