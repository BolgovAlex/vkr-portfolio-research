"""Закрепленные данные опыта и допуск двух пакетов по кассе."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

BASE = "67b2c1b47552c8530e46032b867a209c2a574e22"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M")
FEES = (0, 3, 5, 10, 25, 50)
MICRO_PER_CENT = 10_000
BASE_FEE = 3
REFERENCE_FEE = 10
PACKETS = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
INPUT_DIR = Path("research/hq_reviews/r55/inputs")
DIGESTS = {
    "days.csv": "e9003fdbd381513ee8ef5dd397fccf8f5a6cc3e74fbbf656471298a41d4443d1",
    "positions.csv": "4e7c531b14dbec2bc6dd084bc94ba1d11dcb907634e9c27c7d69c375ede58cff",
    "trades.csv": "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a",
}
TRADE_NUMBERS = ("held", "signed_qty", "mark_cents", "limit_cents", "price_cents", "commission_micro")


class InputStop(ValueError):
    """Расчет от непроверенных входов останавливается."""


def source_rows(root, name):
    try:
        payload = (root / INPUT_DIR / name).read_bytes()
    except OSError as error:
        raise InputStop(f"Не удалось прочитать вход R55: {name}") from error
    if sha256(payload).hexdigest() != DIGESTS[name]:
        raise InputStop(f"SHA-256 не совпал: {name}")
    rows = list(csv.DictReader(payload.decode("utf-8").splitlines()))
    if any(row["scope"] != SCOPE or row["model"] not in MODELS for row in rows):
        raise InputStop(f"Неподдерживаемая область или книга: {name}")
    return rows


def direction(trade):
    return 1 if trade["signed_qty"] > 0 else -1


def slack(trade):
    return direction(trade) * (trade["limit_cents"] - trade["price_cents"])


def load_trades(root):
    symbols = {}
    for position in source_rows(root, "positions.csv"):
        key, symbol = position["security_id"], position["symbol"]
        if not symbol or symbols.setdefault(key, symbol) != symbol:
            raise InputStop(f"Неоднозначный тикер: {key}")

    rows = source_rows(root, "trades.csv")
    if len(rows) != 64:
        raise InputStop("Ожидалось 64 условные сделки")
    keys = set()
    trades = []
    for row in rows:
        numeric = {name: int(row[name]) for name in TRADE_NUMBERS}
        trade = {**row, **numeric}
        key = trade["model"], trade["execution"], trade["security_id"]
        share_count = abs(numeric["signed_qty"])
        if (
            key in keys
            or PACKETS.get(trade["signal"]) != trade["execution"]
            or not share_count
            or min(numeric["mark_cents"], numeric["limit_cents"], numeric["price_cents"]) <= 0
            or slack(trade) < 0
            or numeric["commission_micro"] != BASE_FEE * share_count * numeric["price_cents"]
            or trade["security_id"] not in symbols
        ):
            raise InputStop(f"Не сходится условная сделка: {key}")
        keys.add(key)
        trades.append({**trade, "symbol": symbols[trade["security_id"]]})
    return trades


@dataclass(frozen=True)
class Reserve:
    signal: str
    cash_at_3_micro: int
    prior_buy_units: int
    limit_buy_units: int

    def amounts(self, fee_bp):
        before = self.cash_at_3_micro + (BASE_FEE - fee_bp) * self.prior_buy_units
        reserve = (MICRO_PER_CENT + fee_bp) * self.limit_buy_units
        return before, reserve, before - reserve

    def last_funded_bp(self):
        return Fraction(self.amounts(0)[-1], self.prior_buy_units + self.limit_buy_units)


class Funding:
    """Состояние финансирования до второго исполнения включительно."""

    def __init__(self, stages):
        self.stages = stages

    def __getitem__(self, key):
        model, fee_bp = key
        return self.at(model, fee_bp, max(PACKETS))

    def at(self, model, fee_bp, signal):
        stage_has_cash = (
            stage.amounts(fee_bp)[-1] >= 0
            for stage in self.stages[model]
            if stage.signal <= signal
        )
        return "FIXED" if all(stage_has_cash) else "PRO_FORMA"

    def grid(self):
        for model in MODELS:
            for fee in FEES:
                for stage in self.stages[model]:
                    before, reserve, free = stage.amounts(fee)
                    yield {
                        "model": model, "fee_bp": fee, "signal": stage.signal, "before_micro": before,
                        "reserve_micro": reserve, "free_micro": free,
                        "status": self.at(model, fee, stage.signal), "scope": SCOPE,
                    }

    def limits(self):
        for model in MODELS:
            stages = self.stages[model]
            prefix_limit = min(stage.last_funded_bp() for stage in stages)
            for stage in stages:
                yield {
                    "model": model, "signal": stage.signal,
                    "max_fee_bp_for_signal": stage.last_funded_bp(),
                    "max_fee_bp_for_prefix": prefix_limit, "scope": SCOPE,
                }


def load_funding(root, trades):
    signal_days = {}
    payments_before_second = defaultdict(int)
    for row in source_rows(root, "days.csv"):
        key = row["model"], row["date"]
        if row["date"] <= max(PACKETS):
            if int(row["released_sales_micro"]) or int(row["pending_micro"]):
                raise InputStop("Выручка до второго сигнала требует отдельного учета")
            payments_before_second[row["model"]] += int(row["payments_micro"])
        if row["date"] in PACKETS:
            if key in signal_days:
                raise InputStop(f"Повтор сигнальной кассы: {key}")
            signal_days[key] = int(row["cash_micro"])

    limit_buy_units = defaultdict(int)
    first_buy_units = defaultdict(int)
    first_signal, second_signal = PACKETS
    for trade in trades:
        model, signal, size = trade["model"], trade["signal"], trade["signed_qty"]
        if signal == first_signal:
            if size < 0:
                raise InputStop("В первом пакете найдена продажа")
            first_buy_units[model] += size * trade["price_cents"]
        if size > 0:
            limit_buy_units[model, signal] += size * trade["limit_cents"]

    stages = {}
    for model in MODELS:
        cash0 = signal_days.get((model, first_signal))
        cash1 = signal_days.get((model, second_signal))
        prior = first_buy_units[model]
        if (
            cash0 is None
            or cash1 is None
            or cash0 != 100_000 * 1_000_000
            or cash1 != cash0 - (MICRO_PER_CENT + BASE_FEE) * prior + payments_before_second[model]
            or any(not limit_buy_units[model, signal] for signal in PACKETS)
        ):
            raise InputStop(f"Не сходится сигнальная касса: {model}")
        stages[model] = (
            Reserve(first_signal, cash0, 0, limit_buy_units[model, first_signal]),
            Reserve(second_signal, cash1, prior, limit_buy_units[model, second_signal]),
        )
        if any(stage.amounts(BASE_FEE)[-1] < 0 for stage in stages[model]):
            raise InputStop(f"Исходный пакет не проходит денежный резерв: {model}")
    return Funding(stages)
