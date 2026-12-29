"""Целые глубины, общие для трех книг одного года"""

from dataclasses import dataclass

BOOKS = ("B", "H", "M")
PAIRS = ("B-M", "B-H", "H-M")
REGIONS = ("ALL", "DIAGONAL")


@dataclass
class Grid:
    year: str
    base: dict[str, int | None]
    floor: list[int | str]
    buy: dict[str, list[int | None]]
    sell: dict[str, list[int | None]]

    @property
    def u(self):
        return len(self.floor)-1

    def status(self, x, y):
        if x is None or y is None:
            return "UNKNOWN"
        if not (0 <= x <= self.u and 0 <= y <= self.u):
            raise ValueError("Глубина вне квадрата")
        lo = self.floor[x]
        if isinstance(lo, str):
            return lo
        return "PASS" if y >= lo else "FAIL"

    def capital(self, book, x, y):
        if self.status(x, y) != "PASS":
            return None
        base, buy, sell = self.base[book], self.buy[book][x], self.sell[book][y]
        if base is None or buy is None or sell is None:
            return None
        return base-buy-sell


def difference(left, right):
    if left is None or right is None:
        return None
    return left-right


def bounds(floor, initial, buy, sell, region):
    """Разрыв initial + buy[x] + sell[y], где добавки уже имеют знак"""
    if region not in REGIONS:
        raise ValueError(region)
    empty = dict(min_micro=None, max_micro=None, min_x=None, min_y=None, max_x=None,
                 max_y=None, equality="UNKNOWN", equal_x=None, equal_y=None,
                 loss_of_strict="UNKNOWN", opposite="UNKNOWN")

    def unavailable(reason):
        return dict(status="UNKNOWN", **empty, reason=reason)

    if "UNKNOWN" in floor:
        return unavailable("FRONTIER")
    if not any(isinstance(v, int) for v in floor):
        return dict(status="FAIL", **empty, reason="NO_FEASIBLE_POINT")
    if initial is None:
        return unavailable("BASE")
    if initial == 0:
        raise ValueError("Для исходного строгого порядка нужен ненулевой разрыв")

    # С ростом x допустимый остаток оси y только расширяется
    cursor = len(floor)
    low = high = None
    seen = {}
    smallest = largest = tie = None
    for x, lo in enumerate(floor):
        if not isinstance(lo, int):
            continue
        if region == "DIAGONAL" and x < lo:
            continue
        a = buy[x]
        if a is None:
            return unavailable("BUY")
        part = initial+a
        if region == "DIAGONAL":
            b = sell[x]
            if b is None:
                return unavailable("SELL")
            lower = upper = (part+b, x, x)
            if tie is None and part+b == 0:
                tie = (x, x)
        else:
            if lo > cursor:
                raise ValueError("Нарушена вложенность допустимых отрезков")
            while cursor > lo:
                cursor -= 1
                b = sell[cursor]
                if b is None:
                    return unavailable("SELL")
                seen[b] = cursor
                if low is None or b <= low[0]:
                    low = (b, cursor)
                if high is None or b >= high[0]:
                    high = (b, cursor)
            if low is None or high is None:
                raise ValueError("Пустой допустимый отрезок")
            lower = (part+low[0], x, low[1])
            upper = (part+high[0], x, high[1])
            if tie is None and -part in seen:
                tie = (x, seen[-part])
        # По x идем слева направо, при равенстве сохраняем первый пример
        if smallest is None or lower[0] < smallest[0]:
            smallest = lower
        if largest is None or upper[0] > largest[0]:
            largest = upper
    if smallest is None or largest is None:
        return dict(status="FAIL", **empty, reason="NO_FEASIBLE_POINT")
    margin = smallest[0] if initial > 0 else -largest[0]
    return dict(status="PASS", min_micro=smallest[0], max_micro=largest[0],
                min_x=smallest[1], min_y=smallest[2], max_x=largest[1], max_y=largest[2],
                equality="YES" if tie else "NO", equal_x=tie[0] if tie else None,
                equal_y=tie[1] if tie else None,
                loss_of_strict="YES" if margin <= 0 else "NO",
                opposite="YES" if margin < 0 else "NO", reason="")


def gap(grid, pair, region):
    left, right = pair.split("-")
    initial = difference(grid.base[left], grid.base[right])

    def effect(side):
        return [difference(b, a) for a, b in zip(side[left], side[right], strict=True)]

    row = bounds(grid.floor, initial, effect(grid.buy), effect(grid.sell), region)
    if row["status"] == "PASS":
        for tag in ("min", "max", "equal"):
            x, y = row[tag+"_x"], row[tag+"_y"]
            if x is None:
                continue
            actual = difference(grid.capital(left, x, y), grid.capital(right, x, y))
            target = 0 if tag == "equal" else row[tag+"_micro"]
            if actual != target or (region == "DIAGONAL" and x != y):
                raise ValueError("Свидетель не дает указанной разности")
    return dict(year=grid.year, pair=pair, region=region, **row, initial_micro=initial)
