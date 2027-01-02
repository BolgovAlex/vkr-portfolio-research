"""Концентрация денежной разницы на сохраненном пути R67"""

from collections import Counter, defaultdict

from r208 import feed


PRESENCE = ("both", "left_only", "right_only", "neither")


def _add(a, b):
    return None if a is None or b is None else a + b


def _asset_net(row):
    h, l, q, sent = (row[k] for k in ("h", "l", "q", "sent"))
    m, v, p = (row[k] for k in ("m", "v", "p"))
    feed.require(
        all(type(x) is int for x in (h, l, q, sent))
        and min(h, l) >= 0 and h + q == l and min(0, sent) <= q <= max(0, sent),
        "количество выпуска",
    )
    feed.require(
        all(x is None or (type(x) is int and x >= 0) for x in (m, v))
        and (p is None or (type(p) is int and p > 0)),
        "отметки выпуска",
    )
    fee, earned = row["fee"], row["earned"]
    feed.require(type(fee) is int and fee >= 0 and type(earned) is int, "комиссия или начисление")
    if not q:
        feed.require(p is None and fee == 0, "нулевое исполнение")
    elif p is not None:
        feed.require(fee * 10_000 == 3 * abs(q) * p, "тариф")

    if (l and (m is None or v is None)) or (q and (m is None or p is None)):
        return None
    movement = l * (v - m) if l else 0
    gap = q * (p - m) if q else 0
    return movement - gap + earned - fee


def _day(c):
    rows = c["assets"]
    net = {k: _asset_net(row) for k, row in rows.items()}
    feed.require(
        sum(x["fee"] for x in rows.values()) == c["fee"]
        and sum(x["earned"] for x in rows.values()) == c["earned"],
        "дневные начисления",
    )
    if None not in net.values():
        total = sum(net.values())
        feed.require(total - c["earned"] + c["fee"] == c["price_change"], "цены и исполнения за день")
        feed.require(total == c["nav"] - c["opening"]["nav"], "дневное изменение капитала")
    return net


def _check_pair(left, right, names, prior):
    date, previous = left["date"], left["previous"]
    feed.require(
        (left["book"], right["book"]) == names
        and right["date"] == date and right["previous"] == previous and previous < date
        and left["phase"] == right["phase"] == (feed.LATE if date >= feed.FIRST_SCENARIO else feed.EARLY),
        "пара книг или дата",
    )
    if prior is not None:
        feed.require(
            previous == prior[0]["date"]
            and left["opening"]["nav"] == prior[0]["nav"] and right["opening"]["nav"] == prior[1]["nav"],
            "перенос капитала",
        )
    for k in left["assets"].keys() & right["assets"].keys():
        a, b = left["assets"][k], right["assets"][k]
        feed.require(all(a[t] is None or b[t] is None or a[t] == b[t] for t in ("m", "v")),
                     "разные отметки выпуска")


def _rank(contributions):
    if any(v is None for v in contributions.values()):
        return dict(net=None, top=None, top_amount=None, bottom=None, bottom_amount=None, residual=None,
                    status="UNKNOWN", minimum=None, removed=None, removed_residual=None, before_minimum=None)

    net = sum(contributions.values())
    positive = sorted((k for k, value in contributions.items() if value > 0),
                      key=lambda k: (-contributions[k], k))
    negative = sorted((k for k, value in contributions.items() if value < 0),
                      key=lambda k: (contributions[k], k))
    top = positive[0] if positive else None
    bottom = negative[0] if negative else None
    top_amount, bottom_amount = contributions.get(top, 0), contributions.get(bottom, 0)
    residual = net - top_amount

    removed, remainder, before = [], net, None
    sign = 1 if net > 0 else -1
    for name in positive if net > 0 else negative:
        if sign * remainder <= 0:
            break
        before = remainder
        remainder -= contributions[name]
        removed.append(name)
    return dict(
        net=net, top=top, top_amount=top_amount, bottom=bottom, bottom_amount=bottom_amount,
        residual=residual, status="PASS" if residual > 0 else "FAIL",
        minimum=len(removed), removed=removed, removed_residual=remainder, before_minimum=before,
    )


def _presence(l, r):
    if l:
        return "both" if r else "left_only"
    return "right_only" if r else "neither"


def _held(row):
    return row is not None and row["l"] > 0


def concentration(pairs):
    """Нетировать дневные вклады выпуска до анализа строгого знака"""
    feed.require(bool(pairs), "пустое окно")
    first_l, first_r = pairs[0]
    names = (first_l["book"], first_r["book"])
    feed.require("-".join(names) in feed.PAIRS, "стороны сравнения")

    by_issue, execution_dates = {}, {}
    presence = {key: 0 for key in PRESENCE}
    issue_presence = defaultdict(dict)
    counts = Counter()
    prior = None
    for left, right in pairs:
        _check_pair(left, right, names, prior)
        l_net, r_net = _day(left), _day(right)
        for k in l_net.keys() | r_net.keys():
            a, b = l_net.get(k, 0), r_net.get(k, 0)
            diff = None if a is None or b is None else a - b
            group = _presence(_held(left["assets"].get(k)), _held(right["assets"].get(k)))
            presence[group] = _add(presence[group], diff)
            counts[group] += 1
            by_issue[k] = _add(by_issue.get(k, 0), diff)
            groups = issue_presence[k]
            groups[group] = _add(groups.get(group, 0), diff)

        if left["execution_day"] or right["execution_day"]:
            execution_dates[left["date"]] = (
                left["nav"] - left["opening"]["nav"] - right["nav"] + right["opening"]["nav"]
                if None not in l_net.values() and None not in r_net.values() else None
            )
        prior = (left, right)

    first = first_l["opening"]["nav"] - first_r["opening"]["nav"]
    last = pairs[-1][0]["nav"] - pairs[-1][1]["nav"]
    by_issue = dict(sorted(by_issue.items()))
    ranked = _rank(by_issue)
    if ranked["net"] is not None:
        feed.require(ranked["net"] == last - first == sum(presence.values()), "разложение окна")
    execution = _rank(execution_dates)
    date_amount = execution["top_amount"]
    after_date = ranked["net"] - date_amount if ranked["net"] is not None and date_amount is not None else None
    return dict(
        ranked, by_issue=by_issue, days=len(pairs), opening_gap=first, closing_gap=last,
        nav_change=last - first,
        presence={key: {"net": presence[key], "issue_days": counts[key]} for key in PRESENCE},
        extreme_issue_presence={
            key: {group: issue_presence[key].get(group, 0) for group in PRESENCE}
            for key in (ranked["top"], ranked["bottom"]) if key is not None
        },
        execution_day=dict(
            n=len(execution_dates), top=execution["top"], top_amount=date_amount,
            bottom=execution["bottom"], bottom_amount=execution["bottom_amount"], residual=after_date,
            by_date=execution_dates,
        ),
    )


def study():
    """Три парных разложения на каждой части и всем пути"""
    cases = {}
    for pair in feed.PAIRS:
        pairs = list(feed.matched(pair))
        for window in feed.WINDOWS:
            rows = pairs if window == feed.ALL else [r for r in pairs if r[0]["phase"] == window]
            cases[f"{pair}/{window}"] = concentration(rows)
    primary = cases["B-H/ALL"]
    fields = ("net", "top", "top_amount", "residual", "status", "minimum", "removed", "removed_residual")
    return {
        "cases": cases,
        "summary": {
            "primary": dict(pair="B-H", window=feed.ALL, **{k: primary[k] for k in fields}),
            "annual": {
                pair: {k: cases[f"{pair}/ALL"][k] for k in (*fields, "execution_day")}
                for pair in feed.PAIRS
            },
            "first_scenario": feed.FIRST_SCENARIO,
        },
    }
