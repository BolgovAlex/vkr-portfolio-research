"""Точные границы старых резервов по сохраненным исполнениям R68"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction


BP = 10_000
FEE_BP = 3
MAX_BP = 100
MICRO_PER_CENT = 10_000
MODELS = ("B", "H", "M")


@dataclass(frozen=True)
class Trade:
    model: str
    execution: str
    security: str
    quantity: int
    close: int
    limit: int
    release: str

    @property
    def direction(self):
        return 1 if self.quantity > 0 else -1

    @property
    def side(self):
        return "BUY" if self.quantity > 0 else "SELL"

    @property
    def key(self):
        return (self.execution, self.security, self.side)

    @property
    def available(self):
        return self.execution if self.quantity > 0 else self.release

    @property
    def cap(self):
        return Fraction(self.direction * (self.limit - self.close) * BP, self.close)

    @property
    def gross_rate(self):
        return Fraction(abs(self.quantity) * self.close * MICRO_PER_CENT, BP)

    @property
    def fee_rate(self):
        return self.gross_rate * Fraction(self.direction * FEE_BP, BP)

    @property
    def rate(self):
        return self.gross_rate + self.fee_rate


@dataclass(frozen=True)
class Reserve:
    model: str
    signal: str
    execution: str
    cash: int
    reserve: int
    available: tuple[Trade, ...]
    pending: tuple[Trade, ...]

    @property
    def base_slack(self):
        return self.cash - self.reserve

    @property
    def rate(self):
        return sum((trade.rate for trade in self.available), Fraction(0))


def _read_orders(order_rows):
    counts = Counter()
    reserve_rows = Counter()
    caps = {}
    trades = []
    order_keys = set()
    closing_prices = {}
    for row in order_rows:
        model, signal, execution = row["model"], row["signal"], row["execution"]
        security = row["security_id"]
        full_key = (model, signal, execution, security)
        if full_key in order_keys or model not in MODELS or signal >= execution or not security:
            raise ValueError(f"Недопустимый ключ заявки {full_key}")
        order_keys.add(full_key)
        sent, quantity = int(row["sent"]), int(row["filled"])
        close, limit, fee = int(row["close_cents"]), int(row["limit_cents"]), int(row["fee_micro"])
        if sent == 0 or quantity * sent < 0 or abs(quantity) > abs(sent) or min(close, limit) <= 0:
            raise ValueError(f"Недопустимый объем или цена {full_key}")
        price_key = (execution, security)
        if closing_prices.setdefault(price_key, close) != close:
            raise ValueError(f"Разные назначенные цены {price_key}")
        if fee != abs(quantity) * close * FEE_BP:
            raise ValueError(f"Комиссия расходится с 3 б.п. {full_key}")
        package_key = (model, signal, execution)
        counts[package_key] += 1
        reserve_rows[package_key] += max(sent, 0) * limit * (BP + FEE_BP)
        release = row["release"]
        if (quantity < 0 and release <= execution) or (quantity >= 0 and release):
            raise ValueError(f"Недопустимый срок расчета {full_key}")
        if quantity == 0:
            continue
        trade = Trade(model, execution, security, quantity, close, limit, release)
        if trade.cap < 0:
            raise ValueError(f"Исполнение за исходным лимитом {full_key}")
        caps[trade.key] = min(caps.get(trade.key, trade.cap), trade.cap)
        trades.append(trade)
    return tuple(trades), dict(sorted(caps.items())), counts, reserve_rows


def _check_account_rows(account_rows, trades):
    """Сверяет изменения уже записанной кассы с известными номинальными потоками"""
    accounts = defaultdict(dict)
    cash_flows = Counter()
    for trade in trades:
        nominal = abs(trade.quantity) * trade.close * MICRO_PER_CENT
        fee = abs(trade.quantity) * trade.close * FEE_BP
        cash_flows[trade.model, trade.available] += -trade.direction * nominal - fee
    for row in account_rows:
        model = row["model"]
        date = row["date"]
        if model not in MODELS or date in accounts[model]:
            raise ValueError(f"Неизвестный счет или повтор снимка {model} {date}")
        accounts[model][date] = (int(row["cash_micro"]), row["paid_micro"])
    for model, daily in accounts.items():
        calendar = sorted(daily)
        for previous, date in zip(calendar, calendar[1:]):
            cash, paid = daily[date]
            if paid == "" or cash != daily[previous][0] + cash_flows[model, date] + int(paid):
                raise ValueError(f"Касса не сходится по номинальным потокам {model} {date}")
        for flow_model, date in cash_flows:
            if flow_model == model and calendar[0] <= date <= calendar[-1] and date not in daily:
                raise ValueError(f"Нет сессии доступного денежного потока {model} {date}")
    return accounts


def _read_reserves(batch_rows, accounts, trades, counts, reserve_rows):
    reserves = {}
    for row in batch_rows:
        model, signal, execution = row["model"], row["signal"], row["execution"]
        key = (model, signal, execution)
        if (key in reserves or model not in accounts or signal not in accounts[model]
                or execution not in accounts[model] or signal >= execution):
            raise ValueError(f"Недопустимый пакет {key}")
        reserve = int(row["reserve_micro"])
        if reserve != reserve_rows[key] or int(row["lines"]) != counts[key]:
            raise ValueError(f"Номинальный резерв или размер пакета расходятся с заявками {key}")
        previous = tuple(trade for trade in trades if trade.model == model and trade.execution <= signal)
        observed_cash = accounts[model][signal][0]
        reserves[key] = Reserve(
            model, signal, execution, observed_cash, reserve,
            tuple(trade for trade in previous if trade.available <= signal),
            tuple(trade for trade in previous if trade.available > signal),
        )
    if counts.keys() - reserves.keys() or not reserves:
        raise ValueError("Нет пакета для строк подач или нет резервов")
    return sorted(reserves.values(), key=lambda row: (row.signal, row.model))


def _slack(reserve, caps, radius, *, keywise):
    return reserve.base_slack - sum(
        trade.rate * (min(radius, caps[trade.key]) if keywise else radius)
        for trade in reserve.available
    )


def _segments(reserve, caps):
    drops = defaultdict(Fraction)
    for trade in reserve.available:
        cap = min(caps[trade.key], MAX_BP)
        if cap > 0:
            drops[cap] += trade.rate
    drops[MAX_BP] += 0
    slope = sum(drops.values())
    start, value = Fraction(0), Fraction(reserve.base_slack)
    segments = []
    for stop, drop in sorted(drops.items()):
        end_value = value - (stop - start) * slope
        segments.append((start, stop, value, end_value, slope))
        start, value = stop, end_value
        slope -= drop
    return segments


def _strict_failure_infimum(segments):
    if segments[0][2] < 0:
        return Fraction(0)
    for lo, _, slack_lo, slack_hi, slope in segments:
        if slack_hi < 0:
            return lo + slack_lo / slope
    return None


def _uniform_cash_cap(reserve):
    if reserve.base_slack < 0:
        return Fraction(0)
    return Fraction(reserve.base_slack) / reserve.rate if reserve.rate else None


def _counterexample(boundary, upper):
    if boundary is None or boundary >= upper:
        return None
    next_integer = boundary // 1 + 1
    return Fraction(next_integer) if next_integer <= upper else (boundary + upper) / 2


def _cash_status(slack):
    return "ELIGIBLE" if slack >= 0 else "RESERVE_FAIL"


def _metadata(reserve):
    return {"model": reserve.model, "signal": reserve.signal, "execution": reserve.execution}


def _envelope(reserves, caps):
    """Нижняя огибающая запасов по сигналам на всех радиусах от 0 до 100 б.п."""
    breaks = sorted({Fraction(0), Fraction(MAX_BP), *(cap for cap in caps.values() if 0 < cap < MAX_BP)})
    rows = []
    for lo, hi in zip(breaks, breaks[1:]):
        lines = [
            (reserve, _slack(reserve, caps, lo, keywise=True),
             sum(trade.rate for trade in reserve.available if caps[trade.key] > lo))
            for reserve in reserves
        ]
        cuts = {lo, hi}
        for index, (_, value, slope) in enumerate(lines):
            for _, other_value, other_slope in lines[index + 1:]:
                if slope != other_slope:
                    root = lo + Fraction(value - other_value, slope - other_slope)
                    if lo < root < hi:
                        cuts.add(root)
        cuts = sorted(cuts)
        for start, stop in zip(cuts, cuts[1:]):
            middle = (start + stop) / 2
            reserve, value, slope = min(lines, key=lambda line: line[1] - (middle - lo) * line[2])
            row = {
                **_metadata(reserve),
                "radius_lo_bp": start,
                "radius_hi_bp": stop,
                "min_slack_at_lo_micro": value - (start - lo) * slope,
                "min_slack_at_hi_micro": value - (stop - lo) * slope,
                "loss_slope_micro_per_bp": slope,
            }
            if rows and all(rows[-1][field] == row[field] for field in ("model", "signal", "loss_slope_micro_per_bp")):
                rows[-1]["radius_hi_bp"] = row["radius_hi_bp"]
                rows[-1]["min_slack_at_hi_micro"] = row["min_slack_at_hi_micro"]
            else:
                rows.append(row)
    return rows


def _signal_tables(reserves, caps, reserve_segments, price_domain, uniform_example, keywise_example):
    frontier = []
    segments = []
    prefix_uniform = Fraction(MAX_BP)
    prefix_keywise = Fraction(MAX_BP)
    by_signal = defaultdict(list)
    for reserve in reserves:
        by_signal[reserve.signal].append(reserve)

    for same_signal in by_signal.values():
        day_rows = []
        for reserve in same_signal:
            own_segments = reserve_segments[reserve]
            keywise_cap = _strict_failure_infimum(own_segments)
            uniform_cash_cap = _uniform_cash_cap(reserve)
            package_cap = min((caps[key] for key in caps if key[0] == reserve.execution), default=None)
            prefix_price = min((caps[key] for key in caps if key[0] <= reserve.execution), default=None)
            uniform_signal_bound = min(
                bound for bound in (MAX_BP, uniform_cash_cap, prefix_price) if bound is not None
            )
            baseline_ok = reserve.base_slack >= 0
            keywise_last = (MAX_BP if keywise_cap is None else keywise_cap) if baseline_ok else None
            uniform_last = uniform_signal_bound if baseline_ok else None
            day_rows.append({
                **_metadata(reserve),
                "cash_micro": reserve.cash,
                "reserve_micro": reserve.reserve,
                "base_slack_micro": reserve.base_slack,
                "prior_buy_count": sum(trade.quantity > 0 for trade in reserve.available),
                "released_sale_count": sum(trade.quantity < 0 for trade in reserve.available),
                "unreleased_sale_count": len(reserve.pending),
                "gross_cost_micro_per_bp": sum(trade.gross_rate for trade in reserve.available),
                "fee_delta_micro_per_bp": sum(trade.fee_rate for trade in reserve.available),
                "net_cost_micro_per_bp": reserve.rate,
                "package_common_price_cap_bp": package_cap,
                "prefix_common_price_cap_bp": prefix_price,
                "uniform_cash_cap_bp": uniform_cash_cap,
                "uniform_signal_joint_max_bp": uniform_last,
                "uniform_signal_joint_max_pct": None if uniform_last is None else Fraction(uniform_last, 100),
                "uniform_slack_at_full_period_price_cap_micro": _slack(reserve, caps, price_domain, keywise=False),
                "uniform_slack_at_counterexample_micro": None if uniform_example is None else _slack(
                    reserve, caps, uniform_example, keywise=False
                ),
                "keywise_deficit_infimum_bp": keywise_cap,
                "keywise_signal_max_bp": keywise_last,
                "keywise_signal_max_pct": None if keywise_last is None else Fraction(keywise_last, 100),
                "keywise_slack_at_100bp_micro": own_segments[-1][3],
                "keywise_slack_at_counterexample_micro": None if keywise_example is None else _slack(
                    reserve, caps, keywise_example, keywise=True
                ),
            })
            for lo, hi, slack_lo, slack_hi, slope in own_segments:
                segments.append({
                    **_metadata(reserve),
                    "radius_lo_bp": lo,
                    "radius_hi_bp": hi,
                    "worst_slack_lo_micro": slack_lo,
                    "worst_slack_hi_micro": slack_hi,
                    "loss_slope_micro_per_bp": slope,
                })
        for row in day_rows:
            uniform_bound = row["uniform_signal_joint_max_bp"]
            prefix_uniform = (
                min(prefix_uniform, uniform_bound)
                if prefix_uniform is not None and uniform_bound is not None else None
            )
            keywise_bound = row["keywise_signal_max_bp"]
            prefix_keywise = (
                min(prefix_keywise, keywise_bound)
                if prefix_keywise is not None and keywise_bound is not None else None
            )
        for row in day_rows:
            row["uniform_prefix_joint_max_bp"] = prefix_uniform
            row["keywise_prefix_max_bp"] = prefix_keywise
        frontier.extend(day_rows)
    return frontier, segments


def _witness_reserves(reserves, slack_by_reserve):
    deficits = [reserve for reserve in reserves if slack_by_reserve[reserve] < 0]
    if not deficits:
        minimum = min(slack_by_reserve.values())
        return [(reserve, "TIGHTEST_RESERVE") for reserve in reserves if slack_by_reserve[reserve] == minimum]
    first_signal = min(reserve.signal for reserve in deficits)
    witnesses = []
    for reserve in deficits:
        if reserve.signal != first_signal:
            continue
        same_book_prior = [
            prior for prior in reserves if prior.model == reserve.model and prior.signal < first_signal
        ]
        if same_book_prior:
            witnesses.append((same_book_prior[-1], "LAST_ELIGIBLE_RESERVE_BEFORE_FAILURE"))
        witnesses.append((reserve, "FIRST_FAILED_RESERVE"))
    return witnesses


def _witness_tables(reserves, caps, scenarios):
    witness_rows = []
    witness_keys = []
    witness_trades = []
    for scenario, keywise, radius in scenarios:
        if radius is None:
            continue
        shifts = {key: min(radius, cap) if keywise else radius for key, cap in caps.items()}
        price_ok = all(shifts[key] <= cap for key, cap in caps.items())
        for key, cap in caps.items():
            execution, security, side = key
            witness_keys.append({
                "scenario": scenario,
                "radius_bp": radius,
                "execution": execution,
                "security_id": security,
                "side": side,
                "cap_bp": cap,
                "shift_bp": shifts[key],
                "shift_pct": Fraction(shifts[key], 100),
                "price_condition": "ELIGIBLE" if shifts[key] <= cap else "LIMIT_FAIL",
            })
        slack_by_reserve = {reserve: _slack(reserve, caps, radius, keywise=keywise) for reserve in reserves}
        for reserve, role in _witness_reserves(reserves, slack_by_reserve):
            common = {
                "scenario": scenario,
                "anchor": role,
                "radius_bp": radius,
                **_metadata(reserve),
            }
            cash_effect = commission_effect = Fraction(0)
            for trade in (*reserve.available, *reserve.pending):
                shift = shifts[trade.key]
                available = trade.available <= reserve.signal
                gross = trade.gross_rate * shift if available else Fraction(0)
                fee = trade.fee_rate * shift if available else Fraction(0)
                cash_effect += gross + fee
                commission_effect += fee
                witness_trades.append({
                    **common,
                    "trade_execution": trade.execution,
                    "security_id": trade.security,
                    "side": trade.side,
                    "quantity_signed": trade.quantity,
                    "available_from": trade.available,
                    "available_by_signal": available,
                    "original_price_cents": trade.close,
                    "altered_price_cents": trade.close + Fraction(trade.direction * trade.close, BP) * shift,
                    "limit_cents": trade.limit,
                    "shift_bp": shift,
                    "gross_cost_micro": gross,
                    "fee_delta_micro": fee,
                    "net_cost_micro": gross + fee,
                })
            slack = slack_by_reserve[reserve]
            if reserve.base_slack - cash_effect != slack:
                raise ArithmeticError("Вклад сделок расходится с границей кассы")
            witness_rows.append({
                **common,
                "source_cash_micro": reserve.cash,
                "reserve_micro": reserve.reserve,
                "base_slack_micro": reserve.base_slack,
                "gross_cost_micro": cash_effect - commission_effect,
                "fee_delta_micro": commission_effect,
                "net_cost_micro": cash_effect,
                "remaining_slack_micro": slack,
                "price_status": "ELIGIBLE" if price_ok else "LIMIT_FAIL",
                "reserve_status": _cash_status(slack) if price_ok else "ALGEBRA_ONLY",
            })
    return witness_rows, witness_keys, witness_trades


def cash_analysis(order_rows, batch_rows, account_rows):
    """Сводка и точные таблицы лимитов и кассы на прежних количествах и сроках"""
    trades, caps, counts, reserve_rows = _read_orders(order_rows)
    accounts = _check_account_rows(account_rows, trades)
    reserves = _read_reserves(batch_rows, accounts, trades, counts, reserve_rows)
    price_cap = min(caps.values(), default=None)
    price_domain = min(MAX_BP, price_cap) if price_cap is not None else MAX_BP
    baseline_ok = all(reserve.base_slack >= 0 for reserve in reserves)

    uniform_cash_cap = min(
        (cap for reserve in reserves if (cap := _uniform_cash_cap(reserve)) is not None),
        default=None,
    )
    uniform_joint = min(
        bound for bound in (price_domain, uniform_cash_cap) if bound is not None
    ) if baseline_ok else None
    have_cash_failure_before_limit = uniform_cash_cap is not None and uniform_cash_cap < price_domain
    if baseline_ok:
        uniform_example = _counterexample(
            uniform_joint, price_domain if have_cash_failure_before_limit else MAX_BP
        )
    else:
        uniform_example = Fraction(0)

    reserve_segments = {reserve: _segments(reserve, caps) for reserve in reserves}
    keywise_cash_cap = min((
        cap for parts in reserve_segments.values()
        if (cap := _strict_failure_infimum(parts)) is not None
    ), default=None)
    keywise_joint = (MAX_BP if keywise_cash_cap is None else keywise_cash_cap) if baseline_ok else None
    keywise_example = _counterexample(keywise_cash_cap, MAX_BP) if baseline_ok else Fraction(0)

    frontier, segments = _signal_tables(
        reserves, caps, reserve_segments, price_domain, uniform_example, keywise_example
    )
    witnesses, witness_keys, witness_orders = _witness_tables(reserves, caps, (
        ("UNIFORM_LIMIT_OF_ADMISSION", False, uniform_joint),
        ("UNIFORM_COUNTEREXAMPLE", False, uniform_example),
        ("KEYWISE_LIMIT_OF_ADMISSION", True, keywise_joint),
        ("KEYWISE_COUNTEREXAMPLE", True, keywise_example),
        ("KEYWISE_AT_100_BP", True, Fraction(MAX_BP)),
    ))

    return {
        "summary": {
            "signal_reserves": len(reserves),
            "executed_orders": len(trades),
            "executed_keys": len(caps),
            "validated_cash_transitions": sum(len(calendar) - 1 for calendar in accounts.values()),
            "maximum_test_radius_bp": MAX_BP,
            "uniform_price_cap_bp": price_cap,
            "uniform_price_binding_keys": ["/".join(key) for key, cap in caps.items() if cap == price_cap],
            "uniform_cash_cap_bp": uniform_cash_cap,
            "uniform_joint_cap_bp": uniform_joint,
            "uniform_counterexample_bp": uniform_example,
            "uniform_cash_insufficient_before_price_limit": have_cash_failure_before_limit,
            "keywise_cash_cap_bp": keywise_cash_cap,
            "keywise_joint_cap_bp": keywise_joint,
            "keywise_counterexample_bp": keywise_example,
            "at_base_status": "ELIGIBLE" if baseline_ok else "RESERVE_FAIL",
            "actual_execution_status": "UNKNOWN",
            "after_package_change_status": "UNKNOWN",
            "counterfactual_market_run": "STOP",
        },
        "rows": {
            "cash_frontier.csv": frontier,
            "cash_segments.csv": segments,
            "cash_worst_envelope.csv": _envelope(reserves, caps),
            "cash_witnesses.csv": witnesses,
            "cash_witness_keys.csv": witness_keys,
            "cash_witness_orders.csv": witness_orders,
        },
    }
