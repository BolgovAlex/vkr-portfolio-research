"""Общая прошлая история выпусков для H и M"""

from collections import Counter, defaultdict

from r130 import feed

KEY_TYPES = ("permno", "cusip")
WINDOW = 60
MAX_NAMES = 16
MIN_NAMES = 8
ALL_MONTHS = (1 << WINDOW) - 1
LINK_REASONS = (
    "LINKED", "NO_CURRENT_KEY", "CURRENT_DISPUTED", "CURRENT_SHARED_KEY",
    "NO_COMMON_KEY", "PAST_DISPUTED", "PAST_SHARED_KEY", "COMPETING_LINK", "OTHER_KEY_DIFFERS",
)


class _Identity:
    def __init__(self, rows, place):
        if not isinstance(rows, dict):
            raise ValueError(f"{place}: нужен словарь меток")
        self.keys = {}
        self.owners = defaultdict(set)
        self.disputed = set()
        for ticker, row in rows.items():
            if not isinstance(ticker, str) or not ticker.strip() or not isinstance(row, dict):
                raise ValueError(f"{place}: недопустимая метка или строка")
            tokens = []
            for namespace in KEY_TYPES:
                if namespace not in row:
                    raise ValueError(f"{place}: отсутствует {namespace}")
                key = row[namespace]
                if key is not None:
                    if not isinstance(key, str) or not key.strip():
                        raise ValueError(f"{place}: недопустимый {namespace}")
                    token = (namespace, key)
                    tokens.append(token)
                    self.owners[token].add(ticker)
            self.keys[ticker] = tuple(tokens)
            for field in ("status", "reason"):
                code = row.get(field)
                if isinstance(code, str) and ("AMBIGUOUS" in code or "SHARED_ID" in code):
                    self.disputed.add(ticker)
        self.repeated = {key for key, owners in self.owners.items() if len(owners) > 1}

    def partners(self, tokens):
        return {ticker for key in tokens for ticker in self.owners.get(key, ())}


def _link(ticker, current, previous):
    tokens = current.keys[ticker]
    if ticker in current.disputed:
        return None, "CURRENT_DISPUTED"
    if not tokens:
        return None, "NO_CURRENT_KEY"
    if any(key in current.repeated for key in tokens):
        return None, "CURRENT_SHARED_KEY"
    if any(key in previous.repeated for key in tokens):
        return None, "PAST_SHARED_KEY"

    targets = previous.partners(tokens)
    if not targets:
        return None, "NO_COMMON_KEY"
    if len(targets) != 1:
        return None, "COMPETING_LINK"
    target = next(iter(targets))
    previous_keys = previous.keys[target]
    if target in previous.disputed:
        return None, "PAST_DISPUTED"
    if any(key in previous.repeated for key in previous_keys):
        return None, "PAST_SHARED_KEY"
    if current.partners(previous_keys) != {ticker}:
        return None, "COMPETING_LINK"
    known = dict(previous_keys)
    if any(namespace in known and known[namespace] != key for namespace, key in tokens):
        return None, "OTHER_KEY_DIFFERS"
    return target, "LINKED"


def _dates(signal, history):
    if not isinstance(signal, dict) or signal.get("day") not in feed.DAYS:
        raise ValueError("Нужна дата сигнала из календаря R130")
    if not isinstance(history, (tuple, list)) or len(history) != WINDOW:
        raise ValueError("Нужны ровно 60 завершенных исторических пар")
    dates = feed.dates_for(signal["day"])
    first_position = feed.MONTHS.index(dates[0])
    starts = (feed.MONTHS[first_position - 1], *dates[:-1])
    for start, end, pair in zip(starts, dates, history, strict=True):
        if not isinstance(pair, dict) or (pair.get("start"), pair.get("day")) != (start, end):
            raise ValueError(f"{end}: несовместимые границы исторической пары")
    return dates


def _index_pair(pair):
    day = pair["day"]
    rows = pair.get("rows")
    identity = _Identity(rows, day)
    try:
        available = {}
        for ticker, row in rows.items():
            if type(row["any_known"]) is not bool:
                raise ValueError(f"{day}: any_known должен быть логическим")
            available[ticker] = tuple(sample for sample in feed.SAMPLES if feed.usable(pair, row, sample))
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{day}: нет обязательного поля исторической строки") from exc
    return identity, available


def prepare(signal, history, cache=None):
    """Построить маски всех кандидатов по общему ключу на старте прошлой пары"""
    dates = _dates(signal, history)
    current = _Identity(signal.get("members"), signal["day"])
    try:
        order = feed.candidates(signal)
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{signal['day']}: нет обязательного поля кандидата") from exc
    masks = {sample: dict.fromkeys(order, 0) for sample in feed.SAMPLES}
    reasons = Counter()
    if cache is None:
        cache = {}
    for stale in cache.keys() - set(dates):
        del cache[stale]

    for index, pair in enumerate(history):
        day = dates[index]
        cached = cache.get(day)
        if cached is None or cached[0] is not pair:
            cached = (pair, *_index_pair(pair))
            cache[day] = cached
        _, previous, available = cached
        bit = 1 << index
        for ticker in order:
            target, reason = _link(ticker, current, previous)
            reasons[reason] += 1
            if target is not None:
                for sample in available[target]:
                    masks[sample][ticker] |= bit
    return dates, order, masks, reasons


def joint(order, masks, threshold):
    selected = []
    common = ALL_MONTHS
    for ticker in order:
        intersection = common & masks[ticker]
        if intersection.bit_count() >= threshold:
            selected.append(ticker)
            common = intersection
            if len(selected) == MAX_NAMES:
                break
    return tuple(selected), common if selected else 0


def _baseline(order, masks):
    if not order:
        return 0
    common = ALL_MONTHS
    for ticker in order[:MAX_NAMES]:
        common &= masks[ticker]
    return common


def select_panel(days, order, masks, threshold, *, by_coverage=False):
    """Применить закрепленный проход или диагностический порядок по маске"""
    ranked = sorted(order, key=lambda ticker: -masks[ticker].bit_count()) if by_coverage else order
    selected, common = joint(ranked, masks, threshold)
    baseline = _baseline(order, masks)
    return {
        "selected": selected,
        "common": tuple(day for index, day in enumerate(days) if common & (1 << index)),
        "baseline": tuple(day for index, day in enumerate(days) if baseline & (1 << index)),
        "status": "OK" if len(selected) >= MIN_NAMES else "THIN" if selected else "EMPTY",
    }


def panel(signal, history, sample, threshold) -> dict:
    """Вернуть J16, его общие даты и общий календарь исходного V16"""
    if sample not in feed.SAMPLES or type(threshold) is not int or not 1 <= threshold <= WINDOW:
        raise ValueError("Нужны BASE, EARLY или ANY и целый порог от 1 до 60")
    days, order, masks, _ = prepare(signal, history)
    return select_panel(days, order, masks[sample], threshold)
