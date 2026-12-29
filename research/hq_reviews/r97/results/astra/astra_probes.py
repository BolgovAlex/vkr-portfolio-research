"""Статическая геометрия одной подтвержденной грани. Позиции между пробами не переносятся"""

from fractions import Fraction as Q

from astra_cells import CENT, USD, FEE, confirmed, need
from impact import decompose


REFERENCE = 10*USD


def lot_record(year, model, obs, code) -> dict:
    r = obs.rows[code]
    margins = obs.margins(code)
    fixed = Q(margins["fixed_a_down_micro"])
    return dict(year=year, model=model, signal=obs.signal, date=obs.execution, security_id=code,
                nav_micro=obs.nav, capital=str(obs.a), held=r["held"], target=r["target"],
                mark_cents=r["mark_cents"], goal_micro=str(obs.goal), **margins,
                fixed_a_first_loss_micro=int(fixed)+1,
                loss_error_micro=int(fixed)+1-margins["first_loss_micro"])


def touch(obs, lot):
    """Два аналитических состояния у нижней границы без численного поиска"""
    low = lot["lower_micro"]
    need(low > 0, lot["security_id"], "У нулевого количества нет предыдущего лота")
    v_touch = obs.nav-lot["safe_loss_micro"]
    v_cross = v_touch-1
    # В точке излома берем левый наклон. Все соседние изломы отстоят минимум на цент
    balance = sum(1 if r["held"]*r["mark_cents"]*CENT < low else -1
                  for s, r in obs.rows.items() if s in obs.top)
    slope = 10 + FEE*balance
    t_cross = low-1/slope
    need(obs.required(low) == v_touch and obs.required(t_cross) == v_cross,
         obs.signal, "Бюджет на пороге")
    a_cross = 10*t_cross/v_cross
    nav_part, share_part = decompose(obs.nav, obs.a, v_cross, a_cross)
    need(nav_part+share_part == t_cross-obs.goal, obs.signal, "Вклады не сходятся")
    price = lot["mark_cents"]*CENT
    need(t_cross//price == lot["target"]-1, obs.signal, "Не тот переход")
    return dict(year=lot["year"], model=lot["model"], signal=obs.signal,
                security_id=lot["security_id"], nav_micro=obs.nav, capital=str(obs.a),
                goal_micro=str(obs.goal), mark_cents=lot["mark_cents"], target=lot["target"],
                touch_nav_micro=v_touch, touch_goal_micro=low, touch_target=low//price,
                first_loss_micro=lot["first_loss_micro"], cross_nav_micro=v_cross,
                slope_left=str(slope), cross_capital=str(a_cross), cross_goal_micro=str(t_cross),
                cross_target=t_cross//price, nav_effect_micro=str(nav_part),
                capital_effect_micro=str(share_part), change_micro=str(t_cross-obs.goal),
                fixed_a_target=(v_cross*obs.a/10)//price)


def book(path, scope):
    year, model, _ = scope
    _, signals = confirmed(path, scope)
    need(len(signals) == 12, "lots", "Нужны все сигналы учебной базы", "UNKNOWN")
    lots, summary, edges = [], [], []
    for number, (signal, obs) in enumerate(signals.items(), 1):
        block = [lot_record(year, model, obs, code) for code in sorted(obs.top)]
        lots.extend(block)
        loss = min(x["first_loss_micro"] for x in block)
        gain = min(x["first_gain_micro"] for x in block)
        nearest = [x for x in block if x["first_loss_micro"] == loss]
        up = [x["security_id"] for x in block if x["first_gain_micro"] == gain]
        if number > 1:
            edges.extend(touch(obs, x) for x in nearest)
        summary.append(dict(year=year, model=model, ordinal=number, signal=signal,
                            date=obs.execution, nav_micro=obs.nav, capital=str(obs.a),
                            goal_micro=str(obs.goal), caps=len(block),
                            structural_zeros=len(obs.rows)-len(block),
                            forced=sum(r["forced"] for r in obs.rows.values()),
                            first_loss_micro=loss, down_codes=" ".join(x["security_id"] for x in nearest),
                            first_gain_micro=gain, up_codes=" ".join(up),
                            reference_hits=sum(x["first_loss_micro"] <= REFERENCE for x in block)
                            if number > 1 else None))
    later = summary[1:]
    hits = [r for r in later if r["reference_hits"]]
    closest = min(later, key=lambda x: x["first_loss_micro"])
    nearest_gain = min(later, key=lambda x: x["first_gain_micro"])
    peak = max(lots, key=lambda x: abs(x["loss_error_micro"]))
    total = dict(year=year, model=model, signals=len(summary), caps=len(lots),
                 structural_zeros=sum(s["structural_zeros"] for s in summary),
                 exits=sum(s["forced"] for s in summary), tested=len(later),
                 min_loss_micro=closest["first_loss_micro"], min_loss_signal=closest["signal"],
                 min_gain_micro=nearest_gain["first_gain_micro"], min_gain_signal=nearest_gain["signal"],
                 reference_loss_micro=REFERENCE, sensitive_signals=len(hits),
                 sensitive_keys=sum(s["reference_hits"] for s in hits),
                 first_sensitive_signal=hits[0]["signal"] if hits else None,
                 reference_lag=hits[0]["ordinal"]-2 if hits else None,
                 fixed_over=sum(x["loss_error_micro"] > 0 for x in lots),
                 fixed_under=sum(x["loss_error_micro"] < 0 for x in lots),
                 peak_error_micro=peak["loss_error_micro"], peak_signal=peak["signal"],
                 peak_code=peak["security_id"])
    return dict(lots=lots, signals=summary, crossings=edges, books=[total])
