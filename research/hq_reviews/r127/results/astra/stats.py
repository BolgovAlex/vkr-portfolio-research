"""Счетчики по точным ключам. Версии не образуют общую целевую величину"""

from collections import Counter
from fractions import Fraction


SCREENS = ("members", "eight", "full", "identified", "eight_id", "full_id")
COHORTS = ("ALL", "LEAVING", "STAYING")
DENOM, ANY = "START", "ANY"
PAIR = ("snapshot", "s03")


def sign(x):
    return None if x is None else (x > 0) - (x < 0)


def ratio(num, denom):
    return str(Fraction(num, denom)) if denom else None


def _screens(eight, full, identified, cusip):
    yield "members"
    if eight:
        yield "eight"
    if full:
        yield "full"
    if cusip:
        yield "cusip"
    if identified:
        yield "identified"
        if eight:
            yield "eight_id"
        if full:
            yield "full_id"


def tally(rows, versions):
    """Сгруппировать в памяти только индикаторы и знаки одного месяца"""
    counts, reasons = Counter(), Counter()
    groups = Counter()
    for r in rows.values():
        signs = tuple(sign(r["versions"].get(v)) for v in versions)
        groups[r["eight"], r["full"], r["identified"], r["cusip_candidate"], r["leaving"], signs] += 1
        # После фиксации состава только сужаем верхнюю границу добавки S02
        if r["cusip_candidate"] and all(s is None for s in signs):
            if r["leaving"]:
                counts["cusip_exit"] += 1
            elif not r["start_seen"] or r["end_status"] != "SEEN":
                counts["cusip_no_close"] += 1
            elif r["full"]:
                counts["cusip_full_edges"] += 1
        for v in versions:
            if r["versions"].get(v) is None:
                reasons[v, r["reasons"].get(v, "NOT_SUPPLIED"), r["leaving"]] += 1

    for (eight, full, identified, cusip, leaving, signs), number in groups.items():
        seen = {v: s for v, s in zip(versions, signs, strict=True) if s is not None}
        a, b = [seen.get(v) for v in PAIR]
        for screen in _screens(eight, full, identified, cusip):
            for cohort in ("ALL", "LEAVING" if leaving else "STAYING"):
                counts[cohort, screen, DENOM] += number
                if seen:
                    counts[cohort, screen, ANY] += number
                for v, s in seen.items():
                    counts[cohort, screen, v] += number
                    counts[cohort, screen, v, s] += number
                if a is not None and b is not None:
                    counts[cohort, screen, PAIR, a, b] += number
    return counts, reasons


def breakdown(counts, v, cohort="ALL"):
    """Распад отсутствия ключа и исхода на исходном знаменателе"""
    c = {s: counts[cohort, s, v] for s in SCREENS}
    n = counts[cohort, "members", DENOM]
    keys = counts[cohort, "identified", DENOM]
    no_key, no_y = n - keys, n - c["members"]
    both = n - keys - c["members"] + c["identified"]
    return dict(n=n, known=c["members"], eight=c["eight"], full=c["full"],
                identified=c["identified"], eight_id=c["eight_id"], full_id=c["full_id"],
                no_key=no_key, no_answer=no_y, missing_both=both,
                only_key_missing=no_key-both, only_answer_missing=no_y-both)


def signs(counts, version, cohort="ALL", screen="members"):
    """Точные границы на исходном составе указанной группы при свободных пропусках"""
    n = counts[cohort, screen, DENOM]
    k = counts[cohort, screen, version]
    neg, zero, pos = [counts[cohort, screen, version, x] for x in (-1, 0, 1)]
    if neg + zero + pos != k or k > n:
        raise ValueError(f"Сумма знаков {version} {screen} {cohort}")
    return dict(n=n, known=k, unknown=n-k, negative=neg, zero=zero, positive=pos,
                known_share=ratio(k, n), lower=ratio(pos, n), upper=ratio(pos+n-k, n))


def comparison(counts, cohort, screen):
    cells = {a + "_" + b: counts[cohort, screen, PAIR, i, j]
             for i, a in enumerate(("neg", "zero", "pos"), -1)
             for j, b in enumerate(("neg", "zero", "pos"), -1)}
    return dict(common=sum(cells.values()), opposite=cells["neg_pos"]+cells["pos_neg"],
                only_one_zero=cells["zero_neg"]+cells["zero_pos"]+cells["neg_zero"]+cells["pos_zero"],
                **cells)


def add(items):
    result = Counter()
    for item in items:
        result.update(item)
    return result


def availability(months, windows, v, cohort, screen):
    def level(item):
        return item["counts"][cohort, screen, v]
    nonempty = [w["asof"] for w in windows if w["empty"][cohort, screen, v] == 0]
    worst = min(months, key=level)
    return dict(version=v, cohort=cohort, screen=screen, rows=sum(map(level, months)),
                empty_starts=sum(level(m) == 0 for m in months), worst_start=worst["start"],
                worst_rows=level(worst), worst_members=worst["counts"][cohort, "members", DENOM],
                windows60=len(nonempty), first60=nonempty[0] if nonempty else "STOP")


def loss(months, windows, v, cohort, keyed):
    e, f = ("eight_id", "full_id") if keyed else ("eight", "full")
    pairs = [(m["counts"][cohort, e, v], m["counts"][cohort, f, v]) for m in months]
    return dict(version=v, cohort=cohort, key_required=int(keyed),
                eight=sum(a for a, _ in pairs), full=sum(b for _, b in pairs),
                rows_lost=sum(a-b for a, b in pairs), affected_starts=sum(a>b for a, b in pairs),
                starts_lost=sum(a>0 and b==0 for a, b in pairs),
                windows60_lost=sum(w["empty"][cohort, e, v] == 0 and w["empty"][cohort, f, v] > 0
                                   for w in windows))


def s02_ceiling(counts):
    """Необходимые условия по идентификатору старта и видимости двух краев"""
    def n(screen, version):
        return counts["ALL", screen, version]
    possible = n("cusip", DENOM) - n("cusip", ANY)
    missing = n("members", DENOM) - n("members", ANY)
    limit = possible - counts["cusip_exit"] - counts["cusip_no_close"]
    return dict(no_answer=missing, start_cusip=n("cusip", DENOM), no_answer_cusip=possible,
                outside=counts["cusip_exit"], missing_close=counts["cusip_no_close"],
                max_new=limit, max_new_full=counts["cusip_full_edges"], min_still_missing=missing-limit)


def exit_bias(counts, version, screen):
    """Разность двух долей известности при исключении выбывших"""
    n, k = (counts["ALL", screen, v] for v in (DENOM, version))
    keep, ok = (counts["STAYING", screen, v] for v in (DENOM, version))
    return dict(version=version, screen=screen, n=n, known=k, leaving=n-keep,
                known_leaving=k-ok, all_share=ratio(k, n), staying_share=ratio(ok, keep),
                gain_pp=ratio(100 * (ok*n-k*keep), n*keep))
