"""Границы по числу превышений и массе хвоста без построения траекторий"""

from decimal import Decimal as D, localcontext

from r190 import feed


def _tail_size(windows):
    full, part = divmod(windows, 20)
    return {
        "var_rank_desc": full + 1,
        "full_windows": full,
        "part_twentieths": part,
    }


def _es_bounds(above, total, unknown, published):
    """Сертификаты для низких окончаний и двух верхних границ потерь"""
    limit = D(25)
    half_unit = D("0.0000005")
    low = high = capped = "UNKNOWN"

    # Добавление потерь ниже всех известных только расширяет старый хвост вниз
    if above == 0 or (published is not None and published + half_unit <= limit):
        low = "PASS"
    if 20 * above >= total:
        low = "BREACH"
    if unknown == 0:
        if published is not None and published - half_unit > limit:
            low = "BREACH"
        high = capped = low
    else:
        # Для полного хвоста хватает строгих превышений, включая новые
        if 20 * (above + unknown) >= total:
            high = "BREACH"
            if above:
                capped = "BREACH"
        # Если все новые потери ограничены 25%, максимум достигается на 25%
        if above == 0:
            capped = "PASS"

    return {
        "published_es_pct": None if published is None else format(published, ".12f"),
        "es_low": low,
        "es_high": high,
        "es_at_limit": capped,
        "es_status": low if low == high else "UNKNOWN",
        "es_no_new_excess": low if low == capped else "UNKNOWN",
    }


def identify(risk, total):
    """Один счет, равные массы окон, левый квантиль и включительный лимит"""
    if not isinstance(risk, dict) or risk.get("book") not in feed.BOOKS:
        raise ValueError("STOP book")
    known = risk.get("windows")
    above = risk.get("above_25")
    published = risk.get("es_pct")
    if (
        type(known) is not int
        or type(above) is not int
        or type(total) is not int
        or not 0 <= above <= known <= total
        or known == 0
    ):
        raise ValueError("STOP windows")
    if published is not None and (not isinstance(published, D) or not published.is_finite()):
        raise ValueError("STOP ES")

    unknown = total - known
    allowed = total // 20
    lower, upper = above, above + unknown
    status = "UNKNOWN"
    if lower > allowed:
        status = "BREACH"
    elif upper <= allowed:
        status = "PASS"

    with localcontext() as ctx:
        ctx.prec = 70
        return {
            "book": risk["book"],
            "known": known,
            "total": total,
            "unknown": unknown,
            "above_25": above,
            "max_allowed": allowed,
            "lower_pct": format(D(100) * lower / total, ".12f"),
            "upper_pct": format(D(100) * upper / total, ".12f"),
            "new_to_breach": None if upper <= allowed else max(0, allowed + 1 - lower),
            "safe_to_pass": None if lower > allowed else max(0, upper - allowed),
            "var_status": status,
            "known_tail": _tail_size(known),
            "total_tail": _tail_size(total),
            **_es_bounds(above, total, unknown, published),
        }


def study():
    months, risks = feed.months(), feed.risks()
    strict = sum(1 for m in months if m["strict"])
    if (len(months), strict) != (300, 270) or any(
        m["step"] != i or m["strict"] != (i <= strict)
        or (i > 1 and months[i - 2]["end"] != m["day"])
        for i, m in enumerate(months, 1)
    ):
        raise ValueError("STOP calendar")
    if set(risks) != set(feed.BOOKS) or any(
        r["book"] != b or r["windows"] != strict - 12 + 1 for b, r in risks.items()
    ):
        raise ValueError("STOP risks")
    return {b: identify(risks[b], len(months) - 12 + 1) for b in feed.BOOKS}
