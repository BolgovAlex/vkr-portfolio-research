"""Согласие прогнозов на одной сумме покупок"""

from r161 import feed


def _counts():
    return dict(YES=0, NO=0, UNKNOWN=0)


def agreement(rows) -> dict:
    """Сводка границ минимума и потерь выбранных пакетов по сигналам"""
    all_status = _counts()
    choice_status = _counts()
    candidates = {k: _counts() for k in ("U", "XH", "XB")}
    neither = double_fail = 0

    for s in rows:
        bound = s["bound"]
        status = feed.classify(bound)
        all_status[status] += 1
        if not s["choice"]:
            continue
        choice_status[status] += 1
        verdict = {k: feed.classify(s["regrets"][k]) for k in candidates}
        for k, label in verdict.items():
            candidates[k][label] += 1
        if status == "YES" and verdict["XH"] == verdict["XB"] == "NO":
            neither += 1
        if bound[0] > 2 * feed.DELTA:
            double_fail += 1

    return dict(choice=sum(choice_status.values()), all_status=all_status,
                choice_status=choice_status, candidates=candidates,
                neither=neither, double_fail=double_fail)
