"""Лидер, цена симметрии и проверка совместимости худших оценок"""

from fractions import Fraction

from astra_gap import BOOKS, Grid, difference


def lead(grid: Grid, rows, region):
    result: dict = dict(year=grid.year, region=region, status="UNKNOWN", initial_order="",
                  leader="", initial_lead_micro=None, rival="", min_lead_micro=None,
                  x=None, y=None, leader_buy_micro=None, leader_sell_micro=None,
                  rival_buy_micro=None, rival_sell_micro=None, shrink_micro=None,
                  shrink_fraction=None, strict_leader="UNKNOWN", order_preserved="UNKNOWN")
    base = {m: v for m, v in grid.base.items() if v is not None}
    if len(base) != len(BOOKS):
        return result
    ranking = sorted(BOOKS, key=base.__getitem__, reverse=True)
    top, second, _ = ranking
    original = base[top]-base[second]
    if len(set(base.values())) != len(BOOKS):
        raise ValueError("Исходный порядок должен быть строгим")
    result.update(initial_order=">".join(ranking), leader=top, initial_lead_micro=original)
    candidates = []
    for r in rows:
        a, b = r["pair"].split("-")
        if top not in (a, b):
            continue
        if r["status"] != "PASS":
            result["status"] = r["status"]
            return result
        if top == a:
            candidates.append((r["min_micro"], r["min_x"], r["min_y"], b))
        else:
            candidates.append((-r["max_micro"], r["max_x"], r["max_y"], a))
    margin, x, y, rival = min(candidates)
    values = {m: grid.capital(m, x, y) for m in BOOKS}
    direct = difference(values[top], max(v for m, v in values.items() if m != top and v is not None))
    if None in values.values() or margin != direct:
        raise ValueError("Свидетель отрыва")
    result.update(status="PASS", rival=rival, min_lead_micro=margin, x=x, y=y,
                  leader_buy_micro=grid.buy[top][x], leader_sell_micro=grid.sell[top][y],
                  rival_buy_micro=grid.buy[rival][x], rival_sell_micro=grid.sell[rival][y],
                  shrink_micro=original-margin, shrink_fraction=str(Fraction(original-margin, original)),
                  strict_leader="YES" if margin > 0 else "NO")
    if all(r["status"] == "PASS" for r in rows):
        result["order_preserved"] = "YES" if all(r["loss_of_strict"] == "NO" for r in rows) else "NO"
    return result


def locate(grid, left, right, target):
    """Для каждого эффекта продаж достаточно самого большого y с этим эффектом"""
    ymax = {}
    for y, (a, b) in enumerate(zip(grid.sell[left], grid.sell[right], strict=True)):
        if a is not None and b is not None:
            ymax[b-a] = y
    need = target-(grid.base[left]-grid.base[right])
    for x, floor in enumerate(grid.floor):
        if isinstance(floor, int):
            y = ymax.get(need+grid.buy[left][x]-grid.buy[right][x])
            if y is not None and y >= floor:
                return x, y
    return None, None


def independent(grid, row):
    """Расходы не возрастают по y, поэтому для минимумов капиталов хватает y_min"""
    result: dict = dict(year=grid.year, pair=row["pair"], status=row["status"],
                  left_min_micro=None, left_x=None, left_y=None,
                  right_min_micro=None, right_x=None, right_y=None,
                  min_sum_excess_micro=None, sum_x=None, sum_y=None, joint_minima="UNKNOWN",
                  diff_of_minima_micro=None, attainable_diff="UNKNOWN", diff_x=None, diff_y=None,
                  separate_lower_micro=None, separate_upper_micro=None,
                  shared_min_micro=row["min_micro"], shared_max_micro=row["max_micro"])
    if row["status"] != "PASS":
        return result
    left, right = row["pair"].split("-")
    values = [(grid.capital(left, x, y), grid.capital(right, x, y), x, y)
              for x, y in enumerate(grid.floor) if isinstance(y, int)]
    first, fx, fy = min((a, x, y) for a, b, x, y in values)
    second, sx, sy = min((b, x, y) for a, b, x, y in values)
    excess, ex, ey = min((a-first+b-second, x, y) for a, b, x, y in values)
    dx, dy = locate(grid, left, right, first-second)
    if dx is not None and grid.capital(left, dx, dy)-grid.capital(right, dx, dy) != first-second:
        raise ValueError("Разность отдельных минимумов")
    if excess == 0 and dx is None:
        raise ValueError("Пропущена общая точка минимумов")
    result.update(left_min_micro=first, left_x=fx, left_y=fy,
                  right_min_micro=second, right_x=sx, right_y=sy,
                  min_sum_excess_micro=excess, sum_x=ex, sum_y=ey,
                  joint_minima="YES" if excess == 0 else "NO",
                  diff_of_minima_micro=first-second, attainable_diff="YES" if dx is not None else "NO",
                  diff_x=dx, diff_y=dy, separate_lower_micro=first-grid.base[right],
                  separate_upper_micro=grid.base[left]-second)
    return result


def demos(grid, points):
    rows = []
    for point in points:
        if point["year"] != grid.year:
            continue
        x, y = (int(point[k]) if point[k] else None for k in ("x", "y"))
        state = grid.status(x, y)
        values = {m: grid.capital(m, x, y) for m in BOOKS}
        if state == "PASS" and None in values.values():
            state = "UNKNOWN"
        rows.append(dict(year=grid.year, case=point["case"], x=x, y=y, status=state,
                         **{m+"_micro": v for m, v in values.items()},
                         BM_micro=difference(values["B"], values["M"]),
                         BH_micro=difference(values["B"], values["H"]),
                         HM_micro=difference(values["H"], values["M"])))
    return rows


def restricted(grid, full, diag):
    """Потерянные концы диапазона при проверке только диагонали или границы Парето"""
    result: dict = dict(year=grid.year, pair=full["pair"], status=full["status"],
                  left_loss_micro=None, right_loss_micro=None, pareto_count=None,
                  pareto_min_micro=None, pareto_min_x=None, pareto_min_y=None,
                  pareto_max_micro=None, pareto_max_x=None, pareto_max_y=None)
    if full["status"] != "PASS":
        return result
    a, b = full["pair"].split("-")
    boundary = [(grid.capital(a, x, y)-grid.capital(b, x, y), x, y)
                for x, y in enumerate(grid.floor)
                if isinstance(y, int) and (not x or grid.floor[x-1] != y)]
    low, high = min(boundary), max(boundary, key=lambda p: p[0])
    if not (diag["status"] == "PASS"
            and full["min_micro"] <= diag["min_micro"] <= full["initial_micro"]
            <= diag["max_micro"] <= full["max_micro"]
            and full["min_micro"] <= low[0] <= high[0] <= full["max_micro"]):
        raise ValueError("Нарушена вложенность областей")
    result.update(left_loss_micro=diag["min_micro"]-full["min_micro"],
                  right_loss_micro=full["max_micro"]-diag["max_micro"],
                  pareto_count=len(boundary), pareto_min_micro=low[0],
                  pareto_min_x=low[1], pareto_min_y=low[2], pareto_max_micro=high[0],
                  pareto_max_x=high[1], pareto_max_y=high[2])
    return result
