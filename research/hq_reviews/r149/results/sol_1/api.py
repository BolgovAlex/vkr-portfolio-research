"""Сравнение совместного выбора и сокращения только покупок"""


def compare(row, pct):
    if type(pct) is not int or pct not in (0, 50, 100):
        raise ValueError("Доступность выручки")
    plans, full = row["plans"][pct], row["plans"][100]
    if plans is None or full is None:
        return None
    j, k, w = plans["best"], plans["simple"], plans[plans["winner"]]
    return dict(
        gap=j["stock"] - k["stock"],
        recovered=k["stock"] - w["stock"],
        changed=j["q"] != k["q"],
        outside=any(a > b for a, b in zip(j["q"], full["best"]["q"], strict=True)),
    )
