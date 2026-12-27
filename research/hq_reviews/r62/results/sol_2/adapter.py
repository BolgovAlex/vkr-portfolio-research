from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path


HQ = Path(__file__).resolve().parents[3]
CALENDAR = HQ / "r25/inputs"
START, HORIZON = "2019-12-31", "2020-12-30"
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
CENT = 10_000
ZERO = Fraction(0)
HEADERS = {
    "daily": "model date cash rights pending equity nav price earned fee buy sell".split(),
    "positions": "model date security_id shares cents".split(),
    "orders": "model signal date security_id order limit_cents close_cents fill fee_micro".split(),
}
DAILY_FIELDS = HEADERS["daily"][2:]


class Fault(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}
        self.status = status


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Fault(key, reason, status)


def valid_date(text):
    try:
        return isinstance(text, str) and date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def load_calendar():
    def read(name):
        try:
            with (CALENDAR / (name + ".csv")).open(encoding="utf-8", newline="") as src:
                return list(csv.DictReader(src, strict=True))
        except FileNotFoundError as error:
            raise Fault("calendar/" + name, "Отсутствует закрепленный календарь", "UNKNOWN") from error

    windows = read("windows")
    sessions = read("sessions")
    signal_for = {r["date"]: r["signal"] for r in sessions}
    dates = (START, *signal_for)
    require(len(windows) == 12 and len(sessions) == len(signal_for) == 252
            and all(valid_date(d) for d in dates) and tuple(sorted(dates)) == dates and dates[-1] == HORIZON,
            "calendar", "Не совпадают размер или порядок календаря")
    owned = defaultdict(list)
    for when, signal in signal_for.items():
        owned[signal].append(when)
    require(list(owned) == [r["signal"] for r in windows], "calendar/windows", "Не совпадают сигналы календаря")
    former = START
    for row in windows:
        dates_in_window = owned[row["signal"]]
        require(former == row["signal"] and dates_in_window[0] == row["execution"]
                and dates_in_window[-1] == row["end"] and len(dates_in_window) == int(row["sessions"]),
                "calendar/" + row["signal"], "Окно расходится с сессиями")
        former = row["end"]
    return dates, windows


def input_rows(folder, name, end):
    by_day = defaultdict(list)
    try:
        with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as src:
            reader = csv.DictReader(src, strict=True)
            fields = reader.fieldnames or []
            require(len(fields) == len(HEADERS[name]) and set(fields) == set(HEADERS[name]),
                    name + "/header", "Колонки расходятся со схемой")
            for number, row in enumerate(reader, 2):
                when = row["date"]
                require(valid_date(when), f"{name}/row/{number}/date", "Неверная дата CSV")
                if when <= end:
                    by_day[when].append(row)
    except FileNotFoundError as error:
        raise Fault(name + ".csv", "Отсутствует обязательная таблица", "UNKNOWN") from error
    except (OSError, UnicodeError, csv.Error) as error:
        raise Fault(name + ".csv", f"Ошибка чтения CSV: {type(error).__name__}") from error
    return by_day


def index_day(rows, name, when):
    keyed = {}
    for row in rows:
        model = row["model"]
        security = row.get("security_id", "")
        key = f"{name}/{model}/{when}" + ("/" + security if security else "")
        require(None not in row and None not in row.values() and model in MODELS
                and (name == "daily" or bool(security)), key, "Неверная структура или ключ строки")
        require((model, security) not in keyed, key, "Дубль ключа")
        keyed[model, security] = row
    return keyed


def integer(raw, key, *, signed=False):
    require(raw != "", key, "Отсутствует обязательное значение", "UNKNOWN")
    try:
        value = int(raw)
    except (ValueError, TypeError) as error:
        raise Fault(key, "Ожидается целое число") from error
    require(signed or value >= 0, key, "Ожидается неотрицательное число")
    return value


def value_positions(index, model, day, equity):
    values = {}
    for (book, security), row in index.items():
        if book != model:
            continue
        key = f"positions/{model}/{day}/{security}"
        shares = integer(row["shares"], key + "/shares")
        cents = integer(row["cents"], key + "/cents")
        require(shares > 0 and cents > 0, key, "Запись позиции требует положительного количества и цены")
        values[security] = shares * cents * CENT
    total = sum(values.values())
    prefix = f"positions/{model}/{day}"
    require(total <= equity, prefix, "Сумма позиций превышает стоимость акций в счете")
    require(total == equity, prefix, f"Не оценена часть положительных позиций, {equity - total} миллионных USD", "UNKNOWN")
    return values


def order_totals(index, model, day, signal):
    buy = sell = fee = submitted = filled = 0
    for (book, security), row in index.items():
        if book != model:
            continue
        key = f"orders/{model}/{day}/{security}"
        require(row["signal"] == signal and signal is not None, key, "Подача вне исполнения сигнала")
        order = integer(row["order"], key + "/order", signed=True)
        qty = integer(row["fill"], key + "/fill", signed=True)
        charge = integer(row["fee_micro"], key + "/fee_micro")
        require(order != 0 and order * qty >= 0 and abs(qty) <= abs(order), key, "Количество или знак расходятся с подачей")
        submitted += 1
        if qty:
            cents = integer(row["close_cents"], key + "/close_cents")
            require(cents > 0, key + "/close_cents", "Цена исполнения должна быть положительной")
            buy += max(qty, 0) * cents * CENT
            sell += max(-qty, 0) * cents * CENT
            filled += 1
        else:
            require(charge == 0, key + "/fee_micro", "Комиссия по отказу")
        fee += charge
    return buy, sell, fee, submitted, filled


def checked_frame(panel, when, previous, signal):
    indexed = {name: index_day(table.get(when, ()), name, when) for name, table in panel.items()}
    frame = {}
    for model in MODELS:
        key = f"daily/{model}/{when}"
        source = indexed["daily"].get((model, ""))
        require(source is not None, key, "Нет оценки книги на общей сессии", "UNKNOWN")
        row = {field: integer(source[field], key + "/" + field, signed=field == "price") for field in DAILY_FIELDS}
        nav = row["nav"]
        require(nav == sum(row[k] for k in ("cash", "rights", "pending", "equity")), key + "/nav", "Не сходятся компоненты NAV")
        require(nav > 0, key + "/nav", "Вес относительно нулевой стоимости не определен", "UNKNOWN")
        if previous is not None:
            require(nav == previous[model]["nav"] + row["price"] + row["earned"] - row["fee"],
                    key + "/nav", "Не сходится дневное изменение NAV")
        values = value_positions(indexed["positions"], model, when, row["equity"])
        buy, sell, fee, submitted, filled = order_totals(indexed["orders"], model, when, signal)
        totals = f"orders/{model}/{when}"
        require(buy <= row["buy"] and sell <= row["sell"] and fee <= row["fee"],
                totals, "Исполнения превышают суммы дневного счета")
        require((buy, sell, fee) == (row["buy"], row["sell"], row["fee"]),
                totals, "Неполный журнал исполнений по дневному счету", "UNKNOWN")
        frame[model] = {**row, "values": values, "submitted": submitted, "filled": filled}
    return frame


def number(value):
    """Девять десятичных знаков только на выходе"""
    value = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = max(40, len(str(abs(value.numerator) // value.denominator)) + 15)
        return format(Decimal(value.numerator) / Decimal(value.denominator), ".9f")


def pct(value):
    return number(100 * value)


def series(frames, model):
    return [(i, date, books[model]["nav"]) for i, (date, books) in enumerate(frames)]


def drawdowns(points):
    peak = points[0]
    open_episode = None
    observations, episodes = [], []
    for point in points:
        if point[2] >= peak[2]:
            if open_episode is not None:
                episodes.append({**open_episode, "end": point, "recovery": point})
                open_episode = None
            peak = point
            depth = ZERO
        else:
            depth = 1 - Fraction(point[2], peak[2])
            if open_episode is None:
                open_episode = {"peak": peak, "first": point, "trough": point,
                                "last_underwater": point, "observed": 0, "area": ZERO}
            if point[2] < open_episode["trough"][2]:
                open_episode["trough"] = point
            open_episode["last_underwater"] = point
            open_episode["observed"] += 1
            open_episode["area"] += depth
        observations.append((point, peak, depth))
    if open_episode is not None:
        episodes.append({**open_episode, "end": points[-1], "recovery": None})
    return observations, episodes


def depth_of(episode):
    return 1 - Fraction(episode["trough"][2], episode["peak"][2])


def deepest(points, episodes):
    if not episodes:
        return {"peak": points[0], "trough": points[0], "end": points[0], "recovery": points[0], "observed": 0}
    return max(episodes, key=depth_of)


def episode_row(model, scale, episode):
    peak, trough, end = (episode[key] for key in ("peak", "trough", "end"))
    recovered = episode["recovery"]
    depth = depth_of(episode)
    return {"model": model, "scale": scale, "peak": peak[1], "first_underwater": episode["first"][1],
            "trough": trough[1], "last_underwater": episode["last_underwater"][1],
            "recovery": recovered[1] if recovered else None, "observed_end": end[1],
            "status": "RECOVERED" if recovered else "OPEN_AT_END",
            "peak_nav_micro": peak[2], "trough_nav_micro": trough[2],
            "depth_pct": pct(depth), "depth_ratio": str(depth), "sessions_to_trough": trough[0] - peak[0],
            "elapsed_sessions": end[0] - peak[0],
            "sessions_after_trough_observed": end[0] - trough[0],
            "sessions_from_trough_to_recovery": recovered[0] - trough[0] if recovered else None,
            "sampled_underwater_closes": episode["observed"],
            "daily_underwater_sessions": episode["observed"] if scale == "daily" else None,
            "area_pp_sessions": pct(episode["area"]) if scale == "daily" else None}


def group_period(when, scale):
    if scale == "monthly":
        return when[:7]
    year, week, _ = date.fromisoformat(when).isocalendar()
    return f"{year}-W{week:02d}"


def sampling_calendar(dates, observed):
    selected, info = {}, []
    for scale in ("weekly", "monthly"):
        scheduled = {group_period(when, scale): when for when in dates[1:]}
        retained = {group_period(when, scale): when for when in observed[1:]}
        selected[scale] = {START, *retained.values()}
        for period, last in retained.items():
            stop = scheduled[period]
            edge = "PREFIX_END" if last < stop else "HORIZON_END" if stop == HORIZON else "COMPLETE"
            info.append({"scale": scale, "period": period, "last_observed": last, "last_in_pinned_calendar": stop,
                         "partial_edge": edge != "COMPLETE", "boundary": edge})
    return selected, info


def paired_results(lines, worst):
    rows = []
    for x, y in PAIRS:
        ex, ey = worst[x], worst[y]
        dx, dy = depth_of(ex), depth_of(ey)
        gap = dx - dy
        for base in (x, y):
            ep = worst[base]
            p, t = ep["peak"][0], ep["trough"][0]
            rx = Fraction(lines[x][t][2], lines[x][p][2]) - 1
            ry = Fraction(lines[y][t][2], lines[y][p][2]) - 1
            same = ry - rx
            timing = -ry - dy if base == x else dx + rx
            require(gap == same + timing, f"pairs/{x}-{y}/{base}", "Не сходится разложение просадок")
            rows.append({"pair": f"{x}-{y}", "basis": base, "peak": ep["peak"][1], "trough": ep["trough"][1],
                         "left_return_pct": pct(rx), "right_return_pct": pct(ry),
                         "left_max_drawdown_pct": pct(dx), "right_max_drawdown_pct": pct(dy),
                         "gap_pp": pct(gap), "same_interval_pp": pct(same), "timing_pp": pct(timing),
                         "gap_ratio": str(gap), "same_interval_ratio": str(same), "timing_ratio": str(timing)})
    return rows


def concentration(row):
    nav = row["nav"]
    stock = Fraction(row["equity"], nav)
    weights = {security: Fraction(value, nav) for security, value in sorted(row["values"].items())}
    largest = max(weights, key=weights.get, default=None)
    excess = [security for security, weight in weights.items() if weight > Fraction(1, 10)]
    return stock, largest, weights.get(largest, ZERO), excess


def daily_rows(model, frames, observations):
    rows = []
    for (point, peak, depth), (_, frame) in zip(observations, frames, strict=True):
        i, when, nav = point
        account = frame[model]
        stock, largest, issue, excess = concentration(account)
        rows.append({"model": model, "date": when, "session": i, "nav_micro": nav, "peak": peak[1],
                     "drawdown_pct": pct(depth), "drawdown_ratio": str(depth), "stock_pct": pct(stock),
                     "largest_issue": largest, "largest_issue_pct": pct(issue), "stock_over_80": stock > Fraction(4, 5),
                     "issues_over_10": "|".join(excess), "issues_over_10_count": len(excess),
                     "buy_micro": account["buy"], "sell_micro": account["sell"],
                     "turnover_micro": account["buy"] + account["sell"],
                     "submitted": account["submitted"], "filled": account["filled"]})
    return rows


def window_results(windows, frames, lines, observations):
    positions = {when: i for i, (when, _) in enumerate(frames)}
    end = frames[-1][0]
    rows = []
    for win in windows:
        if win["execution"] > end:
            break
        signal, last = win["signal"], min(win["end"], end)
        start_idx, last_idx = positions[signal], positions[last]
        for model in MODELS:
            entries = [(when, books[model]) for when, books in frames[start_idx + 1:last_idx + 1]]
            stocks = [(when, *concentration(row)) for when, row in entries]
            max_stock = max(stocks, key=lambda a: a[1])
            max_issue = max(stocks, key=lambda a: a[3])
            buying = sum(row["buy"] for _, row in entries)
            selling = sum(row["sell"] for _, row in entries)
            points = lines[model][start_idx:last_idx + 1]
            local = deepest(points, drawdowns(points)[1])
            historical = max(observations[model][start_idx + 1:last_idx + 1], key=lambda q: q[2])
            initial_nav = points[0][2]
            rows.append({"model": model, "signal": signal, "first_session": entries[0][0], "last_observed": last,
                         "expected_end": win["end"], "partial": last < win["end"], "sessions": len(entries),
                         "signal_nav_micro": initial_nav, "end_nav_micro": points[-1][2],
                         "buy_micro": buying, "sell_micro": selling, "turnover_micro": buying + selling,
                         "turnover_pct_signal_nav": pct(Fraction(buying + selling, initial_nav)),
                         "submitted": sum(r["submitted"] for _, r in entries), "filled": sum(r["filled"] for _, r in entries),
                         "stock_max_pct": pct(max_stock[1]), "stock_max_date": max_stock[0],
                         "issue_max_pct": pct(max_issue[3]), "issue_max_id": max_issue[2], "issue_max_date": max_issue[0],
                         "closes_stock_over_80": sum(q[1] > Fraction(4, 5) for q in stocks),
                         "closes_issue_over_10": sum(bool(q[4]) for q in stocks),
                         "issue_days_over_10": sum(len(q[4]) for q in stocks),
                         "local_max_drawdown_pct": pct(depth_of(local)), "local_peak": local["peak"][1],
                         "local_trough": local["trough"][1], "historical_max_drawdown_pct": pct(historical[2]),
                         "historical_peak": historical[1][1], "historical_drawdown_date": historical[0][1]})
    return rows


def summarize(dates, windows, frames, requested):
    seen = [when for when, _ in frames]
    samples, sample_dates = sampling_calendar(dates, seen)
    lines, daily_obs, worst = {}, {}, {}
    summary = {"requested_end": requested, "dates": len(frames), "sessions_per_book": len(frames) - 1, "models": {}}
    rows = {"daily": [], "episodes": [], "windows": [], "pairs": [], "sampling": [],
            "sample_dates": sample_dates, "missed_troughs": []}
    for model in MODELS:
        points = lines[model] = series(frames, model)
        observations, episodes = drawdowns(points)
        daily_obs[model] = observations
        rows["daily"].extend(daily_rows(model, frames, observations))
        global_worst = worst[model] = deepest(points, episodes)
        base_depth = depth_of(global_worst)
        base_duration = global_worst["end"][0] - global_worst["peak"][0]
        summary["models"][model] = {
            "nav_start_micro": points[0][2], "nav_end_micro": points[-1][2],
            "growth_pct": pct(Fraction(points[-1][2], points[0][2]) - 1),
            "max_drawdown_pct": pct(base_depth), "max_drawdown_ratio": str(base_depth),
            "peak": global_worst["peak"][1], "trough": global_worst["trough"][1],
            "recovery": global_worst["recovery"][1] if global_worst["recovery"] and episodes else None,
            "worst_episode_elapsed_sessions": base_duration,
            "worst_episode_sessions_after_trough": global_worst["end"][0] - global_worst["trough"][0],
            "longest_episode_elapsed_sessions": max((e["end"][0] - e["peak"][0] for e in episodes), default=0),
            "underwater_sessions": sum(e["observed"] for e in episodes),
            "area_pp_sessions": pct(sum((e["area"] for e in episodes), ZERO)),
            "episodes": len(episodes), "incomplete_episodes": sum(e["recovery"] is None for e in episodes),
        }
        for scale, keep in (("daily", set(seen)), *samples.items()):
            if scale == "daily":
                point_subset, episode_subset = points, episodes
            else:
                point_subset = [p for p in points if p[1] in keep]
                episode_subset = drawdowns(point_subset)[1]
                for episode in episodes:
                    if episode["trough"][1] not in keep:
                        rows["missed_troughs"].append({"model": model, "scale": scale,
                            "daily_peak": episode["peak"][1], "daily_trough": episode["trough"][1],
                            "daily_depth_pct": pct(depth_of(episode)),
                            "daily_recovery": episode["recovery"][1] if episode["recovery"] else None})
            candidate = deepest(point_subset, episode_subset)
            depth = depth_of(candidate)
            duration = candidate["end"][0] - candidate["peak"][0]
            rows["episodes"].extend(episode_row(model, scale, e) for e in episode_subset)
            rows["sampling"].append({
                "model": model, "scale": scale, "observations_with_start": len(point_subset),
                "max_drawdown_pct": pct(depth), "daily_minus_scale_pp": pct(base_depth - depth),
                "peak": candidate["peak"][1], "trough": candidate["trough"][1],
                "recovery": candidate["recovery"][1] if candidate["recovery"] and episode_subset else None,
                "observed_end": candidate["end"][1],
                "sessions_to_trough": candidate["trough"][0] - candidate["peak"][0], "elapsed_sessions": duration,
                "sessions_after_trough_observed": candidate["end"][0] - candidate["trough"][0],
                "daily_minus_scale_elapsed_sessions": base_duration - duration,
                "sampled_underwater_closes": sum(e["observed"] for e in episode_subset),
                "open_episodes": sum(e["recovery"] is None for e in episode_subset),
                "daily_worst_trough_observed": global_worst["trough"][1] in keep,
            })
    rows["pairs"] = paired_results(lines, worst)
    rows["windows"] = window_results(windows, frames, lines, daily_obs)
    return summary, rows


def analyze(folder, end):
    """Считает показатели на проверенном общем префиксе дневного календаря"""
    result = {"status": "OK", "end": None, "issues": [], "summary": {}, "rows": {}}
    frames = []
    try:
        require(valid_date(end) and START <= end <= HORIZON, "end", "Дата оценки вне горизонта")
        dates, windows = load_calendar()
        require(end in dates, "end", "Дата оценки отсутствует в торговом календаре")
        panel = {name: input_rows(Path(folder), name, end) for name in HEADERS}
        expected = set(dates[:dates.index(end) + 1])
        available = set().union(*(table.keys() for table in panel.values()))
        signal_at_execution = {r["execution"]: r["signal"] for r in windows}
        for when in sorted(expected | available):
            require(when in expected, f"panel/{when}", "Строка вне утвержденного календаря")
            before = frames[-1][1] if frames else None
            books = checked_frame(panel, when, before, signal_at_execution.get(when))
            frames.append((when, books))
    except Fault as error:
        result.update(status=error.status, issues=[error.issue])
    except (OSError, ValueError, TypeError, KeyError) as error:
        result.update(status="STOP", issues=[{"key": "calendar_or_panel", "reason": str(error)}])
    if frames:
        result["end"] = frames[-1][0]
        result["summary"], result["rows"] = summarize(dates, windows, frames, end)
    return result
