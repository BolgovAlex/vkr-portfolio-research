"""Подготовка только из созревших результатов, один раз до передачи ролям"""

from hashlib import sha256
import json
from math import fsum, sqrt, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r172 import feed as previous
from r173.feed import require, EPS, WARM, MODELS


def dot(x, y):
    return fsum(u * v for u, v in zip(x, y, strict=True))


def scale(x, value):
    avg = fsum(x) / len(x)
    w = tuple(z - avg for z in x)
    sd = sqrt(dot(w, w) / len(x))
    if sd <= EPS:
        return (0.0,) * len(x), 0.0, False
    return tuple(z / sd for z in w), (value - avg) / sd, True


def predict(past, h, b):
    require(len(past) >= WARM, "Недостаточное прошлое")
    hs, bs, ys = zip(*past, strict=True)
    m = fsum(ys) / len(ys)
    centered = tuple(y - m for y in ys)
    u, now_u, used_h = scale(hs, h)
    ub = fsum(bs) / len(bs)
    bc = tuple(x - ub for x in bs)
    gamma = dot(u, bc) / dot(u, u) if used_h else 0.0
    residual = tuple(x - gamma * z for x, z in zip(bc, u, strict=True))
    v, now_v, used_b = scale(residual, b - ub - gamma * now_u)
    alpha = dot(u, centered) / (1 + dot(u, u))
    beta = dot(v, centered) / (1 + dot(v, v))
    baseline = m + alpha * now_u
    fitted = baseline + beta * now_v
    values = dict(ZERO=0.0, MEAN=m, RAW_H=h, RAW_B=b, CAL_H=baseline, CAL_HB=fitted)
    require(tuple(values) == MODELS and all(map(isfinite, values.values())), "Прогноз")
    return dict(
        pred=values,
        u=now_u,
        v=now_v,
        alpha=alpha,
        beta=beta,
        used_h=used_h,
        used_b=used_b,
    )


def forecast(history, day, ready, pred):
    mature = [(end, h, b, y) for end, h, b, y in history if end < day]
    entry = dict(
        day=day,
        ready=ready,
        n=len(mature),
        last=mature[-1][0] if mature else None,
        fit=None,
    )
    if ready and len(mature) >= WARM:
        entry["fit"] = predict([x[1:] for x in mature], pred["H"], pred["B"])
    return entry


def generate(root):
    days = previous.DAYS
    tape = iter(previous.archive.events(root, through=days[-2], with_close=True))
    history = []
    records = []
    for day, end in zip(days[:-1], days[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(tag == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        ready = bool(job["ready"])
        pair = previous.signal(src)[1]["BH"] if ready else previous.empty()
        values = pair["pred"]
        records.append(forecast(history, day, ready, values))
        tag, close = next(tape)
        require(
            tag == "close" and (close["day"], close["end"]) == (day, end), "Закрытие"
        )
        if ready:
            r = tuple(None if x is None else previous.q(x) for x in close["actual"])
            y = previous.outcome(pair, r)["d"]
            history.append((end, values["H"], values["B"], y))
    require(
        next(tape, None) is None and len(history) == 205 and len(records) == 270,
        "Календарь",
    )
    require(0 < sum(x["fit"] is not None for x in records) <= 181, "Бюджет")
    return records


def main(root, file):
    require(not file.exists(), "Выход уже существует")
    data = (
        json.dumps(
            generate(root), sort_keys=True, allow_nan=False, separators=(",", ":")
        )
        + "\n"
    ).encode()
    with file.open("xb") as f:
        f.write(data)
    print(sha256(data).hexdigest() + "  predictions.json")


def cli():
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception as exc:
        if str(exc).startswith("UNKNOWN"):
            raise SystemExit("UNKNOWN - нет обязательного исхода") from None
        raise SystemExit("STOP - подготовка прогнозов") from None


if __name__ == "__main__":
    cli()
