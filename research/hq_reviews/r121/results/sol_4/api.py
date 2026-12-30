"""Проводки по сохраненным исходам подач R121."""

from datetime import date
from re import fullmatch

MODELS = ("B", "H", "M")
CENT_MICRO = 10_000
FEE_MICRO_PER_CENT = 3
FIELDS = ("model", "date", "issue", "filled", "buy_micro", "sale_micro", "fee_micro", "release")
SUBMITTED = ("model", "signal", "execution", "issue", "held", "sent", "limit_cents", "required_exit")
OUTCOMES = ("model", "signal", "execution", "issue", "filled", "close_cents", "fee_micro", "release")


def iso_day(raw, source):
    if not isinstance(raw, str):
        raise ValueError(f"{source}: ожидается дата YYYY-MM-DD")
    try:
        value = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{source}: ожидается дата YYYY-MM-DD") from exc
    if value.isoformat() != raw:
        raise ValueError(f"{source}: ожидается дата YYYY-MM-DD")
    return raw


def _integer(raw, source):
    if not isinstance(raw, str) or not fullmatch(r"[+-]?[0-9]+", raw):
        raise ValueError(f"{source}: ожидается целое число")
    return int(raw)


def _identity(row, fields, source):
    if not isinstance(row, dict) or any(not isinstance(row.get(field), str) for field in fields):
        raise ValueError(f"{source}: отсутствует обязательное строковое поле")
    issue = _integer(row["issue"], f"{source}.issue")
    if row["model"] not in MODELS or issue <= 0 or str(issue) != row["issue"]:
        raise ValueError(f"{source}: неизвестная книга или некорректный выпуск")
    signal = iso_day(row["signal"], f"{source}.signal")
    execution = iso_day(row["execution"], f"{source}.execution")
    if signal >= execution:
        raise ValueError(f"{source}: исполнение должно следовать за сигналом")
    return (row["model"], signal, row["issue"]), execution


def _submissions(rows, asof):
    by_key = {}
    by_session = set()
    batches = {}
    for row in rows:
        key, execution = _identity(row, SUBMITTED, "submitted")
        model, signal, issue = key
        if any(field in row for field in ("filled", "close_cents", "fee_micro", "release")):
            raise ValueError(f"submitted: поля результата в подаче {key}")
        if asof is not None and signal > asof:
            raise ValueError(f"submitted: сигнал за срезом {key}")
        if key in by_key or (model, execution, issue) in by_session:
            raise ValueError(f"submitted: неоднозначный ключ {key}")
        if batches.setdefault((model, signal), execution) != execution:
            raise ValueError(f"submitted: разные даты исполнения пакета {key}")
        held = _integer(row["held"], "submitted.held")
        sent = _integer(row["sent"], "submitted.sent")
        limit = _integer(row["limit_cents"], "submitted.limit_cents")
        required = row["required_exit"]
        if held < 0 or sent == 0 or sent < -held or limit <= 0 or required not in ("True", "False"):
            raise ValueError(f"submitted: знак, остаток, лимит или признак выхода {key}")
        if required == "True" and sent != -held:
            raise ValueError(f"submitted: заявка обязательного выхода не равна остатку {key}")
        by_session.add((model, execution, issue))
        by_key[key] = (execution, sent, limit)
    return by_key


def _movement(key, execution, sent, limit, row):
    model, _, issue = key
    filled = _integer(row["filled"], "outcomes.filled")
    fee = _integer(row["fee_micro"], "outcomes.fee_micro")
    release = row["release"]
    close = None if row["close_cents"] in ("", "UNKNOWN") else _integer(row["close_cents"], "outcomes.close_cents")
    if close is not None and close <= 0:
        raise ValueError(f"outcomes: неположительная цена {key}")
    buy = sale = 0
    if filled == 0:
        if fee != 0 or release:
            raise ValueError(f"outcomes: отказ с комиссией или расчетом {key}")
    else:
        if close is None or filled * sent <= 0 or abs(filled) > abs(sent):
            raise ValueError(f"outcomes: цена, знак или размер исполнения {key}")
        if (filled > 0 and close > limit) or (filled < 0 and close < limit):
            raise ValueError(f"outcomes: исполнение нарушает лимит {key}")
        nominal_cents = abs(filled) * close
        if fee != nominal_cents * FEE_MICRO_PER_CENT:
            raise ValueError(f"outcomes: комиссия отличается от 3 б.п. {key}")
        nominal = nominal_cents * CENT_MICRO
        if filled > 0:
            if release:
                raise ValueError(f"outcomes: у покупки задан release {key}")
            buy = nominal + fee
        else:
            if not release or iso_day(release, "outcomes.release") <= execution:
                raise ValueError(f"outcomes: расчет продажи должен следовать за исполнением {key}")
            sale = nominal - fee
    return {
        "model": model, "date": execution, "issue": issue, "filled": str(filled),
        "buy_micro": str(buy), "sale_micro": str(sale), "fee_micro": str(fee), "release": release,
    }


def transfers(submitted, outcomes, asof=None):
    """Вернуть строки движения в формате CSV для физического среза одной или нескольких книг."""
    if not isinstance(submitted, list) or not isinstance(outcomes, list):
        raise ValueError("submitted/outcomes: ожидаются списки строк")
    cutoff = iso_day(asof, "asof") if asof is not None else None
    by_key = _submissions(submitted, cutoff)
    by_outcome = {}
    for row in outcomes:
        key, execution = _identity(row, OUTCOMES, "outcomes")
        if cutoff is not None and execution > cutoff:
            raise ValueError(f"outcomes: исход за срезом {key}")
        if key not in by_key or key in by_outcome:
            raise ValueError(f"outcomes: чужой или повторный ключ {key}")
        planned, sent, limit = by_key[key]
        if planned != execution:
            raise ValueError(f"outcomes: дата отличается от submitted {key}")
        by_outcome[key] = _movement(key, execution, sent, limit, row)
    for key, (execution, _, _) in by_key.items():
        if key not in by_outcome and (cutoff is None or execution <= cutoff):
            raise ValueError(f"outcomes: отсутствует ожидаемый исход {key} на {execution}")
    return sorted(by_outcome.values(), key=lambda row: (row["date"], row["model"], int(row["issue"])))
