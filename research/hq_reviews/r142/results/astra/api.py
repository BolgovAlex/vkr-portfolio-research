"""Сопоставление ES на собственных, интегральных и усредненных весах"""

from math import fsum


def bridge(case):
    """Потеря кандидата минус потеря контроля, в долях капитала"""
    x, y = case["x"], case["y"]
    wx, wy, w = case["wx"], case["wy"], case["w"]
    delta = tuple(a - b for a, b in zip(x, y, strict=True))
    mid = tuple((u + v) / 2 for u, v in zip(wx, wy, strict=True))
    return dict(
        gap=(fsum(a * u for a, u in zip(x, wx, strict=True))
             - fsum(b * v for b, v in zip(y, wy, strict=True))),
        linked=fsum(d * z for d, z in zip(delta, w, strict=True)),
        midpoint=fsum(d * z for d, z in zip(delta, mid, strict=True)),
        interior=sum(z > 0 and u == v == 0 for z, u, v in zip(w, wx, wy, strict=True)),
    )
