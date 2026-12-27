"""Разложение сохраненных количеств и вложений в ценах сигнала"""

from collections import defaultdict
import csv
from datetime import date
from fractions import Fraction as F
from math import ceil
from pathlib import Path
from typing import Any


BOOKS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
STAGES = ("held", "goal", "order", "fill")
CENT_MICRO = 10_000
FEE_BP = 3
BP = 10_000
ACTIVE_COUNT = 16
BEFORE = "before.csv"
DAILY = "daily.csv"
POSITIONS = "positions.csv"
ORDERS = "orders.csv"
SCHEMAS = {
    BEFORE: {"model", "signal", "security_id", "nav_micro", "cash_micro", "mark_cents", "held", "rule",
             "goal", "order", "limit_cents", "reserve_micro"},
    DAILY: {"model", "date", "cash", "equity", "nav"},
    POSITIONS: {"model", "date", "security_id", "shares", "cents"},
    ORDERS: {"model", "signal", "date", "security_id", "order", "limit_cents", "close_cents", "fill", "fee_micro"},
}
ABSENT = {None, "", "UNKNOWN"}


class Defect(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.issue = dict(status=status, key=key, reason=reason)


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Defect(status, key, reason)


def iso_day(value, key):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise Defect("STOP", key, "ожидается дата YYYY-MM-DD")


def integer(value, key, minimum=None):
    need(value not in ABSENT, key, "нет необходимого значения", "UNKNOWN")
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise Defect("STOP", key, "ожидается целое число") from None
    need(minimum is None or result >= minimum, key, "значение ниже допустимой границы")
    return result


def read_groups(path, date_field, signals=None):
    groups = defaultdict(list)
    try:
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.reader(stream, strict=True)
            fields = next(reader, [])
            need(len(set(fields)) == len(fields) and SCHEMAS[path.name] <= set(fields),
                 path.name, "неполный или повторяющийся заголовок")
            day_index = fields.index(date_field)
            for cells in reader:
                if not cells:
                    continue
                today = iso_day(cells[day_index] if day_index < len(cells) else None, f"{path.name}/{date_field}")
                if signals is not None and today not in signals:
                    continue
                need(len(cells) == len(fields), f"{path.name}/{today}", "нарушено число полей")
                row = dict(zip(fields, cells, strict=True))
                model = row["model"]
                need(model in BOOKS, f"{path.name}/{today}/{model}", "неизвестная книга")
                groups[model, today].append(row)
    except FileNotFoundError:
        raise Defect("UNKNOWN", path.name, "нет закрепленной таблицы") from None
    except (UnicodeError, csv.Error):
        raise Defect("STOP", path.name, "некорректный CSV") from None
    return groups


def by_security(rows, prefix):
    result = {}
    for row in rows:
        sid = row["security_id"]
        need(sid and sid not in result, f"{prefix}/{sid}", "пустой или повторный ключ выпуска")
        result[sid] = row
    return result


def limit_cents(mark, change):
    if change > 0:
        return 105 * mark // 100
    return (95 * mark + 99) // 100 if change < 0 else None


def plan_row(source, base) -> dict[str, Any]:
    sid = source["security_id"]
    key = f"before/{base}/{sid}"
    held = integer(source["held"], f"{key}/held", 0)
    goal = integer(source["goal"], f"{key}/goal", 0)
    change = goal - held
    order = integer(source["order"], f"{key}/order")
    mark = integer(source["mark_cents"], f"{key}/mark_cents", 1)
    rule = source["rule"]
    need(rule != "UNKNOWN", f"{key}/rule", "целое количество не подтверждено", "UNKNOWN")
    need(rule == "CELL" or rule == "HOLD" and held > 0 and goal == held, f"{key}/rule",
         "целое количество не согласуется с правилом")
    raw_limit = limit_cents(mark, change)
    if order:
        limit = integer(source["limit_cents"], f"{key}/limit_cents", 1)
        need(limit == limit_cents(mark, order), f"{key}/limit_cents", "лимит расходится с отметкой сигнала")
    else:
        need(source["limit_cents"] == "", f"{key}/limit_cents", "у нулевой подачи есть лимит")
        limit = None
    unit_reserve = raw_limit * (CENT_MICRO + FEE_BP) if raw_limit is not None and change > 0 else 0
    return dict(security_id=sid, mark_cents=mark, held=held, goal=goal, target_change=change, order=order,
                target_limit_cents=raw_limit, limit_cents=limit, buy_reserve_per_share_micro=unit_reserve)


def submitted_package(model, signal, inputs) -> dict[str, Any]:
    """Доказать подачу и резерв только по данным на сигнале"""
    base = f"{model}/{signal}"
    need(inputs, f"before/{base}", "нет зафиксированного пакета", "UNKNOWN")
    controls = {
        tuple(integer(row[field], f"before/{base}/{field}", 1 if field == "nav_micro" else 0)
              for field in ("nav_micro", "cash_micro", "reserve_micro"))
        for row in inputs
    }
    need(len(controls) == 1, f"before/{base}", "расходятся NAV, касса или резерв внутри пакета")
    nav, cash, reserved = controls.pop()
    need(cash <= nav, f"before/{base}/cash_micro", "касса превышает NAV")
    mapped = by_security(inputs, f"before/{base}")
    detail = {sid: plan_row(source, base) for sid, source in sorted(mapped.items())}
    raw_reserve = sum(max(0, row["target_change"]) * row["buy_reserve_per_share_micro"] for row in detail.values())
    factor = F(cash, raw_reserve) if raw_reserve > cash else F(1)
    for sid, row in detail.items():
        raw = row["target_change"]
        scaled = raw * factor if raw > 0 else F(raw)
        expected = scaled.numerator // scaled.denominator
        order = row["order"]
        need(order == expected, f"before/{base}/{sid}/order", "подача расходится с отсечкой по кассе")
        low = ceil(F(order * raw_reserve, raw)) if raw > 0 else None
        high = ceil(F((order + 1) * raw_reserve, raw)) if raw > order >= 0 else None
        row.update(
            model=model, signal=signal, order_shares=row["held"] + order, scaled_target_change=str(scaled),
            cash_cut_shares=raw - order, reserve_goal_micro=max(0, raw) * row["buy_reserve_per_share_micro"],
            reserve_order_micro=max(0, order) * row["buy_reserve_per_share_micro"],
            cash_min_for_order_micro=low, cash_first_more_micro=high,
            extra_cash_for_next_share_micro=high - cash if high is not None else None,
        )
    need(reserved == sum(row["reserve_order_micro"] for row in detail.values()) <= cash,
         f"before/{base}/reserve_micro", "резерв по лимитам с комиссией не согласован с кассой")
    stock = sum(row["held"] * row["mark_cents"] * CENT_MICRO for row in detail.values())
    need(stock + cash <= nav, f"before/{base}/nav_micro", "касса и позиции выше NAV")
    return dict(model=model, signal=signal, nav_micro=nav, cash_micro=cash, reserve_micro=reserved,
                reserve_goal_micro=raw_reserve, cash_factor=str(factor), funding_gap_micro=max(0, raw_reserve - cash),
                reserve_headroom_micro=cash - reserved, securities=detail)


def verify_opening(plan, daily_rows, position_rows):
    base = f'{plan["model"]}/{plan["signal"]}'
    key = f"daily/{base}"
    need(daily_rows, key, "нет закрытого счета на сигнал", "UNKNOWN")
    need(len(daily_rows) == 1, key, "повтор закрытия")
    day = daily_rows[0]
    for field in ("nav", "cash"):
        need(integer(day[field], f"{key}/{field}", 0) == plan[f"{field}_micro"],
             f"{key}/{field}", "счет не согласуется с пакетом")
    positions = by_security(position_rows, f"positions/{base}")
    detail = plan["securities"]
    held = {sid for sid, row in detail.items() if row["held"] > 0}
    omitted, missing = positions.keys() - held, held - positions.keys()
    if omitted:
        raise Defect("STOP", f"positions/{base}/{min(omitted)}", "позиция счета отсутствует в пакете")
    if missing:
        raise Defect("UNKNOWN", f"positions/{base}/{min(missing)}", "нет строки удерживаемой позиции")
    equity = 0
    for sid, row in positions.items():
        key = f"positions/{base}/{sid}"
        shares = integer(row["shares"], f"{key}/shares", 1)
        cents = integer(row["cents"], f"{key}/cents", 1)
        need((shares, cents) == (detail[sid]["held"], detail[sid]["mark_cents"]),
             key, "различаются количество или отметка на сигнал")
        equity += shares * cents * CENT_MICRO
    need(equity == integer(day["equity"], f"daily/{base}/equity", 0),
         f"positions/{base}/equity", "набор положительных остатков не восстанавливает стоимость акций")


def classify_exits(plans, signal):
    """В пакете присутствуют все активные и только удерживаемые выбывшие"""
    possible_active = set.intersection(*(set(plan["securities"]) for plan in plans))
    definitely_active = {sid for plan in plans for sid, row in plan["securities"].items()
                         if row["held"] == 0 or row["goal"] > 0}
    need(len(definitely_active) <= ACTIVE_COUNT <= len(possible_active) and definitely_active <= possible_active,
         f"before/{signal}/active", "пакеты не допускают общий состав из 16 активных выпусков")
    if len(definitely_active) == ACTIVE_COUNT:
        possible_active = definitely_active
    if len(possible_active) == ACTIVE_COUNT:
        definitely_active = possible_active
    for plan in plans:
        for sid, row in plan["securities"].items():
            row["required_exit"] = False if sid in definitely_active else True if sid not in possible_active else None
    if definitely_active != possible_active:
        raise Defect("UNKNOWN", f"before/{signal}/active", "для части нулевых целей обязательность выхода не доказана")


def check_fill(source, row, base, issues):
    key = f'orders/{base}/{row["security_id"]}'
    order = row["order"]
    if not source:
        need(order == 0, key, "нет записи поданной заявки в архиве", "UNKNOWN")
        return 0, 0, "NO_ORDER"
    need(order != 0, key, "сохраненное исполнение без подачи")
    need(integer(source["order"], f"{key}/order") == order
         and integer(source["limit_cents"], f"{key}/limit_cents", 1) == row["limit_cents"], key,
         "количество или лимит исполнения расходятся с подачей")
    fill = integer(source["fill"], f"{key}/fill")
    need(fill * order >= 0 and abs(fill) <= abs(order), key, "исполнение превышает подачу или меняет знак")
    reason = "FILLED" if fill == order else "UNKNOWN"
    fee = None
    try:
        fee = integer(source["fee_micro"], f"{key}/fee_micro", 0)
        close = integer(source["close_cents"], f"{key}/close_cents", 1)
        adverse = (close - row["limit_cents"]) * order > 0
        need(not adverse or fill == 0, key, "ненулевое исполнение за лимитом")
        need(fee == abs(fill) * close * FEE_BP, f"{key}/fee_micro", "комиссия расходится с исполнением")
        if adverse:
            reason = "LIMIT_REJECT"
        elif fill != order:
            raise Defect("UNKNOWN", key, "ограничение исполнения при допустимой цене не установлено")
    except Defect as error:
        if error.issue["status"] == "STOP":
            raise
        issues.append(error.issue)
    return fill, fee, reason


def attach_executions(plan, sources, issues):
    detail = plan["securities"]
    base = f'{plan["model"]}/{plan["signal"]}'
    plan["execution_date"] = None
    for row in detail.values():
        row.update(fill=None, fee_micro=None, execution_status="UNKNOWN", fill_shares=None)
    if sources is None:
        return
    try:
        archive = by_security(sources, f"orders/{base}")
        dates = {iso_day(row["date"], f"orders/{base}/date") for row in sources}
        need(len(dates) <= 1 and (not dates or min(dates) > plan["signal"]),
             f"orders/{base}/date", "архив не относится к одной следующей сессии")
        plan["execution_date"] = min(dates) if dates else None
        extra = archive.keys() - detail.keys()
        if extra:
            raise Defect("STOP", f"orders/{base}/{min(extra)}", "архивная заявка вне состава пакета")
    except Defect as error:
        issues.append(error.issue)
        for row in detail.values():
            row["execution_status"] = error.issue["status"]
        return
    for sid, row in detail.items():
        try:
            fill, fee, status = check_fill(archive.get(sid), row, base, issues)
            row.update(fill=fill, fee_micro=fee, execution_status=status, fill_shares=row["held"] + fill)
        except Defect as error:
            row["execution_status"] = error.issue["status"]
            issues.append(error.issue)


def complete_sum(values):
    values = list(values)
    return sum(value for value in values if value is not None) if None not in values else None


def basis_points(micro, nav):
    return str(F(micro * BP, nav)) if micro is not None else None


def security_metrics(plan):
    nav = plan["nav_micro"]
    for row in plan["securities"].values():
        cent_value = row["mark_cents"] * CENT_MICRO
        for stage, shares in zip(STAGES, (row["held"], row["goal"], row["order_shares"], row["fill_shares"]), strict=True):
            micro = cent_value * shares if shares is not None else None
            row[f"stock_{stage}_micro"] = micro
            row[f"stock_{stage}_bp"] = basis_points(micro, nav)
        for stage, change in zip(STAGES[1:], (row["target_change"], row["order"], row["fill"]), strict=True):
            row[f"turnover_{stage}_micro"] = abs(change) * cent_value if change is not None else None
        row["cash_cut_micro"] = row["cash_cut_shares"] * cent_value
        row["unfilled_change_micro"] = ((row["order"] - row["fill"]) * cent_value if row["fill"] is not None else None)


def package_metrics(plan):
    rows = list(plan["securities"].values())
    nav = plan["nav_micro"]
    result = {key: value for key, value in plan.items() if key != "securities"}
    for field in ("reserve", "reserve_goal", "funding_gap"):
        result[f"{field}_bp"] = basis_points(plan[f"{field}_micro"], nav)
    for stage in STAGES:
        value = complete_sum(row[f"stock_{stage}_micro"] for row in rows)
        result[f"stock_{stage}_micro"] = value
        result[f"stock_{stage}_bp"] = basis_points(value, nav)
    for stage in STAGES[1:]:
        value = complete_sum(row[f"turnover_{stage}_micro"] for row in rows)
        result[f"turnover_{stage}_micro"] = value
        result[f"turnover_{stage}_bp"] = basis_points(value, nav)
    exits = [row for row in rows if row["required_exit"] is True]
    ambiguous = [row for row in rows if row["required_exit"] is None]
    result.update(
        security_count=len(rows), cash_cut_keys=sum(row["cash_cut_shares"] > 0 for row in rows),
        cash_cut_shares=sum(row["cash_cut_shares"] for row in rows),
        cash_cut_micro=sum(row["cash_cut_micro"] for row in rows),
        limit_refusals=sum(row["execution_status"] == "LIMIT_REJECT" for row in rows),
        limit_refused_micro=sum(row["turnover_order_micro"] for row in rows if row["execution_status"] == "LIMIT_REJECT"),
        unresolved_fill_keys=sum(row["fill"] is None for row in rows),
        fill_status="STOP" if any(row["execution_status"] == "STOP" for row in rows)
        else "UNKNOWN" if any(row["fill"] is None for row in rows) else "OK",
        fee_micro=complete_sum(row["fee_micro"] for row in rows),
        exits_known=len(exits), exits_unknown=len(ambiguous),
        exits_order_micro=sum(row["turnover_order_micro"] for row in exits) if not ambiguous else None,
        exits_order_known_micro=sum(row["turnover_order_micro"] for row in exits),
        exits_fill_micro=complete_sum(row["turnover_fill_micro"] for row in exits) if not ambiguous else None,
        exits_refused=sum(row["execution_status"] == "LIMIT_REJECT" for row in exits),
    )
    return result


def stock_at(row, stage):
    if row is None:
        return 0
    return row[f"stock_{stage}_micro"]


def shares_at(row, stage):
    if row is None:
        return 0
    return row[stage if stage in ("held", "goal") else f"{stage}_shares"]


def absolute_sum(values):
    return sum(abs(value) for value in values)


def normalized_difference(key_rows, left_nav, right_nav, stage):
    result = {}
    for sid, (left, right) in key_rows.items():
        a, b = stock_at(left, stage), stock_at(right, stage)
        if a is None or b is None:
            return None
        result[sid] = F(a, left_nav) - F(b, right_nav)
    return result


def vector_step(after, before):
    if after is None or before is None:
        return None
    return {sid: after[sid] - before[sid] for sid in before}


def summarize_pair(left, right, comparable):
    pair = f'{left["model"]}-{right["model"]}'
    signal = left["signal"]
    first, second = left["securities"], right["securities"]
    keys = sorted(first.keys() | second.keys())
    key_rows = {sid: (first.get(sid), second.get(sid)) for sid in keys}
    lnav, rnav = left["nav_micro"], right["nav_micro"]
    result: dict[str, Any] = dict(pair=pair, signal=signal, issue_count=len(keys),
                                  before_status="OK" if comparable else "UNKNOWN")
    gaps = {}
    for stage in STAGES:
        gap = normalized_difference(key_rows, lnav, rnav, stage) if comparable else None
        gaps[stage] = gap
        values: dict[str, int | str | None] = dict.fromkeys((
            "distance_bp", "stock_gap_bp", "composition_distance_bp", "nominal_distance_micro", "distance_shares"
        ))
        if gap is not None:
            lvec = [stock_at(a, stage) for a, _ in key_rows.values()]
            rvec = [stock_at(b, stage) for _, b in key_rows.values()]
            lequity, requity = sum(lvec), sum(rvec)
            values.update(
                distance_bp=str(BP * absolute_sum(gap.values())), stock_gap_bp=str(BP * sum(gap.values())),
                nominal_distance_micro=absolute_sum(a - b for a, b in zip(lvec, rvec, strict=True)),
                distance_shares=absolute_sum(shares_at(a, stage) - shares_at(b, stage) for a, b in key_rows.values()),
            )
            if lequity and requity:
                values["composition_distance_bp"] = str(BP * absolute_sum(
                    F(a, lequity) - F(b, requity) for a, b in zip(lvec, rvec, strict=True)
                ))
        for field, value in values.items():
            name, unit = field.rsplit("_", 1)
            result[f"{name}_{stage}_{unit}"] = value
    for key, step in (
        ("target_change", vector_step(gaps["goal"], gaps["held"])),
        ("cash_cut_change", vector_step(gaps["order"], gaps["goal"])),
        ("fill_change", vector_step(gaps["fill"], gaps["order"])),
        ("submitted_change", vector_step(gaps["order"], gaps["held"])),
        ("executed_change", vector_step(gaps["fill"], gaps["held"])),
    ):
        result[f"distance_{key}_bp"] = str(BP * absolute_sum(step.values())) if step is not None else None
    held = result["distance_held_bp"]
    for name in ("target", "submitted", "executed"):
        value = result[f"distance_{name}_change_bp"]
        result[f"inherited_gt_{name}"] = F(held) > F(value) if held is not None and value is not None else None

    details = []
    for sid, (a, b) in key_rows.items():
        row: dict[str, Any] = dict(pair=pair, signal=signal, security_id=sid,
                                   mark_cents=(a if a is not None else b)["mark_cents"])
        for stage in STAGES:
            left_stock, right_stock = stock_at(a, stage), stock_at(b, stage)
            known = comparable and left_stock is not None and right_stock is not None
            row[f"stock_gap_{stage}_bp"] = str(BP * (F(left_stock, lnav) - F(right_stock, rnav))) if known else None
            row[f"stock_gap_{stage}_micro"] = left_stock - right_stock if known else None
            row[f"share_gap_{stage}"] = shares_at(a, stage) - shares_at(b, stage) if known else None
        details.append(row)
    result["fill_status"] = "OK" if gaps["fill"] is not None else "UNKNOWN"
    return result, details


def analyze(folder: Path, fixed: Path) -> dict[str, Any]:
    """Разобрать все доступные зафиксированные пакеты без переноса состояний"""
    issues, plans, opening_status, reported, detail = [], {}, {}, [], []
    pairs, pair_detail = [], []
    try:
        sources = read_groups(folder / BEFORE, "signal")
        need(sources, BEFORE, "нет строк сохраненных решений", "UNKNOWN")
    except Defect as error:
        return dict(status=error.issue["status"], rows=[], issues=[error.issue], security_rows=[], pairs=[], pair_security_rows=[])
    signals = sorted({signal for _, signal in sources})
    for signal in signals:
        same_signal = []
        for model in BOOKS:
            try:
                package = submitted_package(model, signal, sources.get((model, signal), []))
                for row in package["securities"].values():
                    row["required_exit"] = None
                plans[model, signal] = package
                same_signal.append(package)
            except Defect as error:
                issues.append(error.issue)
        if same_signal:
            try:
                classify_exits(same_signal, signal)
            except Defect as error:
                issues.append(error.issue)

    opening = []
    for file in (DAILY, POSITIONS):
        try:
            opening.append(read_groups(fixed / file, "date", signals))
        except Defect as error:
            issues.append(error.issue)
    if len(opening) == 2:
        daily, positions = opening
        for key, plan in plans.items():
            try:
                verify_opening(plan, daily.get(key, []), positions.get(key, []))
                opening_status[key] = "OK"
            except Defect as error:
                issues.append(error.issue)
                opening_status[key] = error.issue["status"]
    try:
        executions = read_groups(fixed / ORDERS, "signal", signals)
    except Defect as error:
        issues.append(error.issue)
        executions = None

    for key, plan in plans.items():
        attach_executions(plan, executions.get(key, []) if executions is not None else None, issues)
        security_metrics(plan)
        row = package_metrics(plan)
        row["opening_status"] = opening_status.get(key, "UNKNOWN")
        reported.append(row)
        detail.extend(plan["securities"].values())

    for signal in signals:
        for left, right in PAIRS:
            left_key, right_key = (left, signal), (right, signal)
            if left_key not in plans or right_key not in plans:
                continue
            one, two = plans[left_key], plans[right_key]
            first, second = one["securities"], two["securities"]
            conflicts = sorted(sid for sid in first.keys() & second.keys()
                               if first[sid]["mark_cents"] != second[sid]["mark_cents"])
            for sid in conflicts:
                issues.append(Defect("STOP", f"pairs/{left}-{right}/{signal}/{sid}", "разные отметки выпуска").issue)
            opened = (opening_status.get(left_key), opening_status.get(right_key))
            comparable = opened == ("OK", "OK") and not conflicts
            pair_row, pair_rows = summarize_pair(one, two, comparable)
            if conflicts or "STOP" in opened:
                pair_row.update(before_status="STOP", fill_status="STOP")
            elif any(row["execution_status"] == "STOP" for row in (*first.values(), *second.values())):
                pair_row["fill_status"] = "STOP"
            pairs.append(pair_row)
            pair_detail.extend(pair_rows)
    status = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN" if issues else "OK"
    return dict(status=status, issues=issues, rows=reported, security_rows=detail, pairs=pairs, pair_security_rows=pair_detail)
