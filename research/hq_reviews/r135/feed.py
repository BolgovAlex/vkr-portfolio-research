"""Последовательные прогнозы на текущем составе и разовые переводы покупок H"""

import sys
from pathlib import Path
from math import fsum
import numpy as np
from scipy.stats import rankdata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as prior
from r134.results.sol_4.model import Forecaster

DAYS, STRICT_END, FEE = prior.DAYS, prior.STRICT_END, prior.FEE
FIELDS = (*prior.FIELDS, "age", "historical_mean")
LINK = ("keep", "low_vol", "tenure", "logit")
RANK = ("reversal", "historical", "boost", "ridge", "stumps", "trees")
WARMUP = 24
LIMIT = 0.01
TOL = 1e-10


def ranks(v):
    x = np.asarray(v, dtype=float)
    if not len(x) or not np.isfinite(x).all():
        raise ValueError("Некорректный ранг")
    return (rankdata(x, method="average", axis=0) - 0.5) / len(x) - 0.5


def propose(order, score):
    x, c = order["x"], order["c"]
    if len(c) != len(x) or np.shape(score) != (len(x),) or not np.isfinite(score).all():
        raise ValueError("Не все оценки доступны")
    cap = 0.1 * (1.0 - order["fee"])
    best = None
    for i, xi in enumerate(x):
        purchase = xi - c[i]
        if purchase <= 0:
            continue
        for j, xj in enumerate(x):
            if xj < c[j]:
                continue
            size = min(purchase, cap - xj, LIMIT)
            difference = float(score[j]) - float(score[i])
            if size > 0 and difference > 0:
                candidate = difference, size, -i, -j
                if best is None or candidate > best:
                    best = candidate
    if best is None:
        return None
    _, d, i, j = best
    return -i, -j, float(d)


def allocation(order, move):
    y = list(order["x"])
    if move is None:
        return tuple(y)
    i, j, d = move
    if not (0 <= i < len(y) and 0 <= j < len(y) and i != j and 0 < d <= LIMIT):
        raise ValueError("Перевод")
    c = order["c"]
    if y[i] - c[i] < d or y[j] < c[j]:
        raise ValueError("Нет покупки")
    y[i] -= d
    y[j] += d
    turnover = order["e"] + fsum(abs(a - b) for a, b in zip(y, c, strict=True))
    a = 1.0 - order["fee"]
    if (
        min(y) < -TOL
        or max(y) > 0.1 * a + TOL
        or fsum(y) > 0.8 * a + TOL
        or abs(turnover - order["turnover"]) > TOL
        or abs(fsum(y) - fsum(order["x"])) > TOL
    ):
        raise ValueError("Лимит, доля или оборот")
    return tuple(y)


def signal(row, p, train, history):
    job = row["job"]
    today = job["day"]
    key_train = tuple(v for v in train if v["end"] < today)
    link_train = tuple(v for v in history if v.end < today)
    if len(link_train) != p.training_days or p.status not in {
        "NO_ADMISSION",
        "WARMUP",
        "OK",
    }:
        raise ValueError("Граница обучения")
    s = dict(
        day=today,
        end=job["end"],
        order=row["books"]["H"],
        ready=job["ready"],
        train=key_train,
        link_train=link_train,
        rank_ok=job["ready"] and len(key_train) >= WARMUP,
        link_ok=p.status == "OK",
        scores={},
        features=np.empty((0, len(FIELDS))),
        link_features=p.features,
    )
    if not job["ready"]:
        return s
    mean = np.asarray(job["history"], dtype=float).mean(axis=0)
    x = ranks(np.column_stack((job["features"], p.ages, mean)))
    s["features"] = x
    if s["link_ok"]:
        s["scores"].update(
            low_vol=-x[:, FIELDS.index("volatility_21_annualized")],
            tenure=-p.tenure,
            logit=-p.logit,
        )
    if s["rank_ok"]:
        s["scores"].update(
            reversal=-x[:, FIELDS.index("momentum_21")],
            historical=prior.scenarios(job, prior.historical(job)).mean(axis=0),
            boost=prior.scenarios(job, row["nodes"]).mean(axis=0),
        )
    return s


def walk(root, predict, *, through=DAYS[-1]):
    engine = Forecaster(prior.FIELDS)
    past = []
    pending = None
    flow = prior.events(root, with_close=True, through=through)
    for event, row in flow:
        if event != "signal":
            raise ValueError("Сигнал")
        p, answer = engine.observe(row["job"])
        s = signal(row, p, past, engine.history)
        extra = predict(s)
        if (
            not isinstance(extra, dict)
            or s["scores"].keys() & extra.keys()
            or "keep" in extra
        ):
            raise ValueError("Состав оценок")
        scores = {**s["scores"], **extra}
        order = s["order"]
        moves = {k: propose(order, v) for k, v in scores.items()}
        deliveries = {k: allocation(order, m) for k, m in moves.items()}
        deliveries["keep"] = order["x"]
        if pending is not None:
            if pending["end"] != s["day"] or (answer is None) == pending["ready"]:
                raise ValueError("Переход между составами")
            pending["lost"] = answer.y if answer is not None else None
            pending["next_ready"] = s["ready"]
            yield pending
        flag, close = next(flow)
        if flag != "close" or close["day"] != s["day"]:
            raise ValueError("Закрытие")
        actual = close["actual"]
        pending = {
            k: s[k] for k in ("day", "end", "ready", "rank_ok", "link_ok", "order")
        }
        pending.update(
            scores=scores,
            moves=moves,
            weights=deliveries,
            actual=actual,
            lost=None,
            next_ready=None,
        )
        if s["ready"] and None not in actual:
            past.append(
                dict(day=s["day"], end=s["end"], X=s["features"], y=ranks(actual))
            )
    if pending is None:
        raise ValueError("Нет сигналов")
    yield pending
