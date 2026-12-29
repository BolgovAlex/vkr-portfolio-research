"""Сопоставление готовых сигналов Келли. Ввод и вывод только через analyze"""

from astra_cells import CENT, Issue, check_envelope, confirmed, need


def decompose(v0, a0, v1, a1):
    """Сначала меняем NAV при прежней доле, затем долю при новом NAV"""
    return (v1-v0)*a0/10, v1*(a1-a0)/10


def crossing(target, price, old_goal, new_goal):
    """Возвращает первую пересеченную границу при движении от старой цели"""
    low, high = target*price, (target+1)*price
    need(low <= old_goal < high, "target", "Не подтверждена исходная ячейка")
    if new_goal < low:
        return "DOWN", low
    if new_goal >= high:
        return "UP", high
    return "NONE", None


def compare_key(before, after, code):
    left, right = before.rows.get(code), after.rows.get(code)
    row: dict[str, int | str | None] = dict(
        signal=before.signal, date=before.execution, security_id=code,
        base_nav_micro=before.nav, changed_nav_micro=after.nav,
        base_capital=str(before.a), changed_capital=str(after.a),
        nav_changed=before.nav != after.nav,
    )
    for label, obs, item in (("base", before, left), ("changed", after, right)):
        row[label+"_target"] = item["target"] if item else None
        row[label+"_goal_micro"] = str(obs.money(code)) if item else None
        row[label+"_held"] = item["held"] if item else None
    row.update(mark_cents=(left or right)["mark_cents"], target_delta=None,
               goal_delta_micro=None, nav_effect_micro=None, capital_effect_micro=None,
               lower_gap_micro=None, upper_gap_micro=None, first_boundary_micro=None,
               crossing=None)
    if left is None or right is None:
        # Только дополнительный выход вне активного набора. Пропущенная цель неизвестна
        row["kind"] = "BASE_ONLY" if right is None else "CHANGED_ONLY"
        return row
    need(left["mark_cents"] == right["mark_cents"], code, "Сменилась отметка сигнала")
    row["target_delta"] = right["target"]-left["target"]
    if code not in before.top:
        row["kind"] = "EXIT" if left["forced"] else "ZERO"
        row["goal_delta_micro"] = "0"
        return row
    price = left["mark_cents"]*CENT
    low = left["target"]*price
    direction, edge = crossing(left["target"], price, before.goal, after.goal)
    nav, share = decompose(before.nav, before.a, after.nav, after.a)
    need(nav+share == after.goal-before.goal, code, "Разложение цели не сошлось")
    row.update(kind="CAP", goal_delta_micro=str(after.goal-before.goal),
               nav_effect_micro=str(nav), capital_effect_micro=str(share),
               lower_gap_micro=str(before.goal-low), upper_gap_micro=str(low+price-before.goal),
               first_boundary_micro=edge, crossing=direction)
    return row


def compare(base, changed):
    scope = check_envelope(base)
    year, model, through = scope
    need(scope == check_envelope(changed),
         "scope", "Нужны одинаковые год, модель и последнее закрытие")
    dates, a = confirmed(base, scope)
    other_dates, b = confirmed(changed, scope)
    need(dates == other_dates, "daily", "Различаются подтвержденные даты")
    need(a.keys() == b.keys(), "signal", "Нет парного подтверждения сигнала", "UNKNOWN")
    first_nav = first_target = None
    total = same = unpaired = composition = 0
    rows = []
    first_for_code = set()
    for signal, left in a.items():
        right = b[signal]
        need(left.execution == right.execution, signal, "Не совпали даты исполнения")
        nav_changed = left.nav != right.nav
        if nav_changed and first_nav is None:
            first_nav = signal
        keys = left.rows.keys() | right.rows.keys()
        unmatched = left.rows.keys() ^ right.rows.keys()
        unpaired += len(unmatched)
        composition += int(bool(unmatched))
        differences = 0
        for code in sorted(keys):
            row = compare_key(left, right, code)
            different = row["target_delta"] not in (0, None)
            row["first_for_security"] = different and code not in first_for_code
            if different:
                first_for_code.add(code)
                differences += 1
            rows.append(row)
        total += differences
        if differences and first_target is None:
            first_target = signal
        if nav_changed and not differences and not unmatched:
            same += 1
    lag = None
    if first_nav and first_target and first_nav <= first_target:
        lag = list(a).index(first_target)-list(a).index(first_nav)
    totals = dict(changed_targets=total, first_target_signal=first_target,
                  first_nav_signal=first_nav, nav_changed_same_targets=same,
                  confirmed_signals=len(a), unmatched_keys=unpaired,
                  composition_changes=composition, lag_signals=lag)
    return dict(status="OK", year=year, model=model, through=through, totals=totals, rows=rows)


def analyze(base: dict, changed: dict) -> dict:
    """Анализ двух уже обрезанных подтвержденных префиксов, направление R97 минус R93"""
    try:
        return compare(base, changed)
    except Issue as exc:
        return exc.answer
