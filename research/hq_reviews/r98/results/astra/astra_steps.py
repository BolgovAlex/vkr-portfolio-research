"""Точный обход объединения ценовых ступеней трех книг"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as Q
from math import ceil

from astra_model import MAX, MODELS, PAIRS, require


@dataclass(frozen=True)
class Cell:
    lo: Q
    hi: Q
    nav: dict

    @property
    def included(self):
        return int(self.hi == 0)

    def gap(self, pair):
        return self.nav[pair[0]]-self.nav[pair[2]]


def events(fills, end=MAX):
    # Равные цены объединяем для скорости, равные точки разных цен объединяем по дроби
    price_ticks = defaultdict(lambda: defaultdict(int))
    for f in fills:
        price_ticks[f.cents][f.model] += f.tick
    jumps = defaultdict(lambda: defaultdict(int))
    for c, ticks in price_ticks.items():
        for k in range(ceil(c*Q(end)/10000)):
            move = jumps[Q(10000*k, c)]
            for model, tick in ticks.items():
                move[model] += tick
    return jumps


def cells(nav, jumps, end=MAX):
    # На каждом пороге действует старое значение, справа действует новый вектор
    yield Cell(Q(0), Q(0), nav.copy())
    if not end:
        return
    bounds = sorted({Q(0), *jumps, Q(end)})
    current = nav
    for lo, hi in zip(bounds, bounds[1:]):
        delta = jumps.get(lo, {})
        current = {m: current[m]-delta.get(m, 0) for m in MODELS}
        yield Cell(lo, hi, current)


def clip(curve, limit):
    if limit is None:
        return []
    out = []
    for c in curve:
        if c.hi <= limit:
            out.append(c)
        elif c.lo < limit:
            out.append(Cell(c.lo, limit, c.nav))
            break
        else:
            break
    return out


def order(nav):
    # Равенство сохраняется, порядок имен внутри места только для вывода
    groups = defaultdict(list)
    for m in MODELS:
        groups[nav[m]].append(m)
    return ">".join("=".join(groups[x]) for x in sorted(groups, reverse=True))


def lead(c):
    values = sorted(c.nav.values(), reverse=True)
    return values[0]-values[1]


def rank(nav, m):
    return 1+sum(v > nav[m] for v in nav.values())


def sign(x):
    return int(x > 0)-int(x < 0)


def locate(condition, curve):
    return next((c for c in curve if condition(c)), None)


def hit(prefix, cell, last):
    if cell is None:
        status = "NOT_REACHED"
    elif last is None:
        status = "NO_DOMAIN"
    elif cell.lo < last or (cell.lo == last and cell.included):
        status = "IN_DOMAIN"
    else:
        status = "DIAGNOSTIC_ONLY"
    return {prefix+"_bp": cell.lo if cell else None,
            prefix+"_included": cell.included if cell else None,
            prefix+"_status": status,
            prefix+"_witness_bp": (min(cell.hi, last) if status == "IN_DOMAIN"
                                  else cell.hi if cell else None)}


def linear_status(root, last):
    if root is None or not 0 <= root <= MAX:
        return "NOT_REACHED"
    if last is None:
        return "NO_DOMAIN"
    return "IN_DOMAIN" if root <= last else "DIAGNOSTIC_ONLY"


def extrema(curve, value):
    if not curve:
        return dict(min_micro=None, min_bp=None, max_micro=None, max_bp=None)
    small, large = min(curve, key=value), max(curve, key=value)
    return dict(min_micro=value(small), min_bp=small.hi,
                max_micro=value(large), max_bp=large.hi)


def discrepancy(pair, curve, initial, slope):
    # На каждой ступени модуль отклонения от прямой выпуклый
    best, where, attained = None, None, None
    for c in curve:
        for x, closed in ((c.lo, c.included), (c.hi, 1)):
            error = abs(c.gap(pair)-initial+x*slope)
            if best is None or (error, closed) > (best, attained):
                best, where, attained = error, x, closed
    return dict(error_sup_micro_q=best, error_at_bp=where, error_attained=attained)


def pair_row(year, pair, curve, valid, last, slope, linear_last):
    initial = curve[0].gap(pair)
    direction = sign(initial)
    require(direction != 0, "Нет исходного строгого знака")
    diff = slope[pair[0]]-slope[pair[2]]
    root = Q(initial)/diff if diff else None
    nonstrict = opposite = equal = back = None
    flips = sign_changes = rises = falls = moves = 0
    prev, prev_strict = initial, direction
    for c in curve:
        gap = c.gap(pair)
        s = sign(gap)
        if gap != prev:
            moves += 1
            rises += int(gap > prev)
            falls += int(gap < prev)
            sign_changes += int(s != sign(prev))
        if s and s != prev_strict:
            flips += 1
            prev_strict = s
        if nonstrict is None and s != direction:
            nonstrict = c
        if equal is None and s == 0:
            equal = c
        if opposite is None and s == -direction:
            opposite = c
        if opposite and back is None and s == direction:
            back = c
        prev = gap
    return dict(year=year, pair=pair, last_bp=last, initial_micro=initial,
                **extrema(valid, lambda c: c.gap(pair)),
                **hit("first_nonstrict", nonstrict, last),
                **hit("first_opposite", opposite, last),
                **hit("first_equal", equal, last),
                **hit("first_return", back, last),
                first_mode=("TIE" if nonstrict and nonstrict.gap(pair) == 0
                            else "JUMP" if nonstrict else "NONE"),
                cells_all=len(curve), cells_common=len(valid), gap_changes=moves,
                increases=rises, decreases=falls, sign_changes=sign_changes,
                strict_reversals=flips, slope_difference_micro_q=diff,
                linear_root_bp=root, linear_last_bp=linear_last,
                linear_status=linear_status(root, linear_last),
                **discrepancy(pair, valid, initial, diff))


def orders(year, curve, last):
    """Сжимаем смежные ячейки с одинаковым порядком, сохраняя статус области"""
    rows = []
    for c in curve:
        value = order(c.nav)
        status = "NO_DOMAIN" if last is None else ("IN_DOMAIN" if c.hi <= last else "DIAGNOSTIC_ONLY")
        if rows and (rows[-1]["order"], rows[-1]["status"]) == (value, status):
            rows[-1]["right_bp"] = c.hi
            rows[-1]["cells"] += 1
        else:
            rows.append(dict(year=year, status=status, order=value, left_bp=c.lo,
                             left_included=c.included, right_bp=c.hi, right_included=1,
                             cells=1, witness_bp=c.hi, lead_micro=lead(c),
                             **{m+"_micro": c.nav[m] for m in MODELS}))
    return rows


def changes(year, curve, last):
    results = []
    for before, after in zip(curve, curve[1:]):
        for pair in PAIRS:
            left, right = before.gap(pair), after.gap(pair)
            if sign(left) != sign(right):
                results.append(dict(year=year, pair=pair, boundary_bp=after.lo,
                                    **hit("after", after, last),
                                    at_micro=left, right_micro=right,
                                    mode="TIE" if not right else "EXIT_TIE" if not left else "JUMP",
                                    order_at=order(before.nav), order_right=order(after.nav),
                                    **{m+"_tick_micro": before.nav[m]-after.nav[m] for m in MODELS}))
    return results


def rankings(curve, prefix):
    items = {}
    for c in curve:
        label = order(c.nav)
        if label not in items:
            items[label] = c
    out = {prefix+"orders": "|".join(items), prefix+"leaders":
           "".join(m for m in MODELS if any(rank(c.nav, m) == 1 for c in items.values()))}
    for m in MODELS:
        out[prefix+m+"_places"] = " ".join(map(str, sorted({rank(c.nav, m) for c in items.values()})))
    return out


def leader_row(year, curve, valid, last, slope, linear_last):
    nav = curve[0].nav
    initial = max(MODELS, key=lambda m: nav[m])
    require(lead(curve[0]) > 0, "Ожидается единственный исходный лидер")

    def margin(c):
        return c.nav[initial]-max(c.nav[m] for m in MODELS if m != initial)

    loss = locate(lambda c: margin(c) <= 0, curve)
    strict = locate(lambda c: margin(c) < 0, curve)
    back = locate(lambda c: strict and c.lo > strict.lo and margin(c) > 0, curve)
    roots = [(Q(nav[initial]-nav[m])/(slope[initial]-slope[m]), m)
             for m in MODELS if m != initial and slope[initial] > slope[m]]
    root = min((x for x, _ in roots), default=None)
    rivals = "".join(m for x, m in roots if x == root)
    nearest = min(valid, key=lead) if valid else None
    lead_changes = 0
    old = initial
    for c in curve:
        current = "".join(m for m in MODELS if c.nav[m] == max(c.nav.values()))
        lead_changes += int(current != old)
        old = current
    return dict(year=year, last_bp=last, initial_leader=initial,
                cells_common=len(valid), cells_all=len(curve),
                **rankings(valid, "common_"), **rankings(curve, "all_"),
                min_lead_micro=lead(nearest) if nearest else None,
                min_lead_bp=nearest.hi if nearest else None,
                nearest_order=order(nearest.nav) if nearest else None,
                **hit("first_loss", loss, last), **hit("first_behind", strict, last),
                **hit("first_return", back, last), leader_changes=lead_changes,
                linear_last_bp=linear_last, linear_loss_bp=root, linear_rival=rivals,
                linear_loss_status=linear_status(root, linear_last),
                linear_loss_included=int(root <= MAX) if root is not None else None,
                linear_behind_bp=root if root is not None and root < MAX else None,
                linear_behind_included=0 if root is not None and root < MAX else None,
                linear_minus_step_bp=root-loss.lo if root is not None and loss else None)
