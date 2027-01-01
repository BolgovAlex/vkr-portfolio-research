"""Сертификаты фиксированных порядков R171 без поиска перестановок"""

from fractions import Fraction as Q
from typing import Any

from r171 import feed


def _interval(law, budget):
    """Отрезок допустимых порогов и контроль прямым заполнением хвоста"""
    losses = sorted(law, reverse=True)
    n = len(losses)
    feed.require(n > 0, "STOP - пустой закон")
    whole, part = divmod(n, 20)
    separate = 20 * sum(losses[:whole]) + part * losses[whole] <= n * budget

    lo, hi = None, Q(budget)
    possible = True
    total = 0
    for k, loss in enumerate(losses, 1):
        total += loss
        a, b = n - 20 * k, n * budget - 20 * total
        if a == 0:
            possible = possible and b >= 0
        elif a > 0:
            hi = min(hi, Q(b, a))
        else:
            edge = Q(b, a)
            lo = edge if lo is None else max(lo, edge)
    interval = (lo, hi) if possible and lo is not None and lo <= hi else None
    feed.require((interval is not None) == separate, "STOP - расхождение отдельного ES")
    return interval


def _risks(laws, budget):
    h, b = (_interval(law, budget) for law in laws)
    if h is None or b is None:
        return False, False
    return max(h[0], b[0]) <= min(h[1], b[1]), True


def _leg(book, paths, j, plan, counts):
    st = feed.Stage(book, paths, j)
    checked = {}

    def node(mask):
        if mask not in checked:
            state: dict[str, Any] = feed.previous.partial(book, st.purchases(mask))
            cash = state["cash"] + (state["due"] if j == 1 else feed.ZERO)
            feed.require(cash >= 0 and min(state["y"], default=0) >= 0, "STOP - состояние")
            common, separate = _risks(st.losses(mask), st.budget)
            feed.require(common == st.safe(mask), "STOP - проверка общего порога")
            checked[mask] = (common, separate)
        return checked[mask]

    # Простой порядок проверяем до конца даже после обнаружения отказа
    bad = None
    for length in range(len(st.order) + 1):
        common, separate = node((1 << length) - 1)
        counts["simple_nodes"] += 1
        counts["simple_unsafe"] += int(not common)
        counts["missed_separate"] += int(separate and not common)
        if not common and bad is None:
            bad = length
    feed.require((bad is None) == (plan["status"] == "BASE"), "STOP - простой порядок")

    if plan["status"] in ("BASE", "ROUTE"):
        order = plan["order"]
        feed.require(
            sorted(order) == sorted(st.order)
            and (tuple(order) == st.order) == (plan["status"] == "BASE"),
            "STOP - состав порядка",
        )
        bits = {i: 1 << s for s, i in enumerate(st.order)}
        mask = 0
        feed.require(node(mask)[0], "STOP - начало пути")
        for i in order:
            mask |= bits[i]
            feed.require(node(mask)[0], "STOP - небезопасный узел пути")
        feed.require(mask == st.full, "STOP - незавершенный этап")
    else:
        feed.require(plan["order"] is None, "STOP - порядок без допуска")

    if j == 0:
        # Нулевой бит относится к крупнейшей первой покупке, а не к бумаге 0
        omission = not node(st.full ^ 1)[0] if st.order else None
        feed.require(omission is book["route"]["omit"], "STOP - пропуск крупнейшей покупки")
        if omission:
            counts["omitted_breach"] += 1
            if node(0)[0] and node(st.full)[0]:
                counts["subgroup"] += 1
                status = book["route"]["status"]
                label = {"BASE": "ok", "ROUTE": "ok", "STOP": "stop", "UNKNOWN": "unknown"}
                counts["subgroup_" + label[status]] += 1


def certify(rows):
    """Отдельный счет префиксов и полных пакетов по каждой книге"""
    result = {
        key: dict(active=0, base=0, route=0, stop=0, unknown=0,
                  simple_nodes=0, simple_unsafe=0, missed_separate=0, certified=0,
                  omitted_breach=0, subgroup=0, subgroup_ok=0, subgroup_stop=0, subgroup_unknown=0)
        for key in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for key, counts in result.items():
            book = row["books"][key]
            route = book["route"]
            legs, status = route["legs"], route["status"]
            feed.require(
                len(legs) == 2 and all(leg["status"] in feed.STATES for leg in legs)
                and feed.resolve([leg["status"] for leg in legs]) == status,
                "STOP - статус пакета",
            )
            for j, plan in enumerate(legs):
                _leg(book, row["paths"], j, plan, counts)
            counts["active"] += 1
            counts[status.lower()] += 1
            counts["certified"] += int(status in ("BASE", "ROUTE"))
    return result
