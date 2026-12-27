"""Сравнение обязательных выходов внутри общего наблюдаемого горизонта"""

from collections import Counter
from fractions import Fraction
from typing import Any

from positions import MODELS, REGIMES, check, history, position, price_at


def exit_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    return row["regime"], row["signal"], row["date"], row["security_id"]


def exit_fields(key: tuple[str, str, str, str]) -> dict[str, Any]:
    return dict(zip(("regime", "signal", "date", "security_id"), key, strict=True))


def common_exits(paths) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    dates = {regime: min(paths[regime, model].last for model in MODELS) for regime in REGIMES}
    keyed, reports = {}, []
    for regime, last in dates.items():
        counts = Counter()
        active_match = signals = 0
        reference = paths[regime, MODELS[0]]
        for day in reference.windows:
            if day > last:
                break
            windows = {model: paths[regime, model].windows[day] for model in MODELS}
            signal = windows[MODELS[0]].signal
            check(all(window.signal == signal for window in windows.values()), f"Разное окно {regime}/{day}")
            signals += 1
            active_match += len({window.active for window in windows.values()}) == 1
            for model, window in windows.items():
                refused = []
                for sid, order in window.orders.items():
                    if not order["required_exit"]:
                        continue
                    fact = position(window, sid)
                    check(fact["quote_active_flag"] == "0" and fact["before"]["shares"] > 0
                          and fact["target_shares"] == 0 and fact["ordered_change"] == -fact["before"]["shares"],
                          f"Обязательный выход расходится с остатком, целью или составом {regime}/{model}/{day}/{sid}")
                    check(fact["filled"] in (0, fact["ordered_change"]),
                          f"Частичный обязательный выход {regime}/{model}/{day}/{sid}")
                    if fact["row_status"] == "REFUSED":
                        refused.append(sid)
                    key = (regime, signal, day, sid)
                    keyed.setdefault(key, {})[model] = fact["row_status"]
                    counts[fact["row_status"]] += 1
                check(len(refused) == len(window.unfilled) and set(refused) == set(window.unfilled),
                      f"Расходятся причины обязательных отказов {regime}/{model}/{day}")

        model_sets = Counter("".join(group) for key, group in keyed.items() if key[0] == regime)
        reports.append(dict(regime=regime, last_common=last, common_signals=signals, same_active_signals=active_match,
                            keys=sum(model_sets.values()), by_obligated_models=dict(model_sets),
                            filled_orders=counts["FILLED"], refused_orders=counts["REFUSED"]))
    detail = [dict(exit_fields(key), models=statuses) for key, statuses in sorted(keyed.items())]
    return reports, detail


def check_refusal(path, fact, row):
    window = path.windows[row["date"]]
    sid = row["security_id"]
    key = f"{path.regime}/{path.model}/{row['date']}/{sid}"
    mark = price_at(window.signal_prices, "signal", sid, key)
    execution = price_at(window.execution_prices, "execution", sid, key)
    check(fact["row_status"] == "REFUSED" and fact["continuation"] == "STOP" and fact["required_exit"] is True
          and fact["fee_micro"] == 0 and window.fills[sid]["release"] is None
          and row["date"] == path.last and path.reason == "REQUIRED_EXIT",
          f"Отказ обязательной продажи не подтвержден {key}")
    check(mark == window.marks.get(sid) == fact["before"]["mark_cents"] == int(row["mark_cents"])
          and Fraction(window.quotes[sid]["mark_usd"]) * 100 == mark
          and execution == fact["fill_price_cents"] == int(row["close_cents"]) < fact["limit_cents"] == int(row["limit_cents"]),
          f"Отметка, цена или лимит расходятся с опубликованным отказом {key}")
    check(fact["before"]["shares"] == fact["after"]["shares"] == int(row["shares"])
          and fact["after"]["value_micro"] == int(row["holding_at_close_micro"]),
          f"Остаток после отказа расходится со сводкой {key}")
    return mark, execution, fact["limit_cents"]


def changes(track):
    return [
        {"signal": row["signal"], "date": row["date"], "filled": row["filled"],
         "held_before": row["before"]["shares"], "held_after": row["after"]["shares"],
         "target_shares": row["target_shares"], "target_rule": row["target_rule"],
         "ordered_change": row["ordered_change"], "price_cents": row["fill_price_cents"],
         "active_set_member": row["active_set_member"], "required_exit": row["required_exit"]}
        for row in track if row["filled"]
    ]


def refusal_histories(paths, rows, details) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    expected = {(exit_key(row), row["model"]): row for row in rows}
    observed = {(exit_key(group), model) for group in details for model, status in group["models"].items()
                if status == "REFUSED"}
    check(len(expected) == len(rows) and expected.keys() == observed, "Таблица отказов расходится с проверенными журналами")
    keys = sorted({key for key, _ in expected})
    histories, comparisons = [], []
    for key in keys:
        regime, signal, day, sid = key
        report = exit_fields(key)
        books, prices = {}, set()
        for model in MODELS:
            path = paths[regime, model]
            track = history(path, sid, day)
            final = track[-1]
            movement = changes(track)
            openings = [row for row in movement if row["held_before"] == 0 and row["held_after"] > 0]
            row = expected.get((key, model))
            window = path.windows[day]
            books[model] = {
                **final,
                "first_open_date": openings[0]["date"] if openings else None,
                "position_changes": len(movement),
                "issue_turnover_to_signal_micro": sum(item["issue_turnover_micro"] for item in track[:-1]),
                "book_turnover_through_day_micro": window.gross_before + window.turnover,
                "required_filled_in_window": sum(fill["required_exit"] and fill["filled"] != 0 for fill in window.fills.values()),
                "required_refused_in_window": len(window.unfilled),
            }
            if row is not None:
                prices.add(check_refusal(path, final, row))
                check(bool(openings), f"Не найдена покупка перед обязательным выходом {regime}/{model}/{sid}")
                histories.append(dict(report, model=model, opening_dates=[item["date"] for item in openings],
                                      filled_changes=movement, signal_history=track, observed_end=path.last,
                                      terminal_micro=path.terminal, year_status="UNKNOWN"))
        check(len(prices) == 1, f"Разные цены одного условного отказа {regime}/{signal}/{sid}")
        mark, execution, limit = next(iter(prices))
        comparisons.append(dict(report, books=books, mark_cents=mark, execution_cents=execution, limit_cents=limit,
                                refused_models=[model for model in MODELS if (key, model) in expected]))
    return histories, comparisons
