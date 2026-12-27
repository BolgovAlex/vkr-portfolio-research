import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction


WIDTH = 16
SCENARIOS = 60
WEIGHT = Fraction(1, 20)
FLOOR = -WIDTH * WEIGHT
BP = 10_000
METHODS = {"H": "history", "B": "boosted_market"}
UNKNOWN = "UNKNOWN"


class EvidenceError(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}


def require(condition, key, reason):
    if not condition:
        raise EvidenceError(key, reason)


def exact(raw, key):
    try:
        value = Decimal(raw)
        require(value.is_finite(), key, "Значение должно быть конечным")
        return Fraction(value)
    except (ArithmeticError, TypeError, ValueError) as error:
        if isinstance(error, EvidenceError):
            raise
        raise EvidenceError(key, "Ожидается десятичная запись числа") from error


def integer(raw, key):
    value = exact(raw, key)
    require(value.denominator == 1, key, "Ожидается целое число")
    return value.numerator


def iso(raw, key):
    try:
        normalized = date.fromisoformat(raw).isoformat()
    except (ValueError, TypeError) as error:
        raise EvidenceError(key, "Ожидается дата ISO") from error
    require(raw == normalized, key, "Ожидается календарная дата ISO")
    return raw


def indexed(path, keys, fields=()):
    records = {}
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames or []
            require(len(set(columns)) == len(columns) and set((*keys, *fields)) <= set(columns),
                    path.name, "Заголовок не соответствует схеме")
            for row in reader:
                require(None not in row and all(v is not None for v in row.values()),
                        f"{path.name}/{reader.line_num}", "Число полей строки не совпало со схемой")
                index = tuple(row[k] for k in keys)
                key = "/".join((path.name, *index))
                require(all(index) and index not in records, key, "Пустой или повторный ключ")
                records[index] = row
    except FileNotFoundError as error:
        raise EvidenceError(path.name, "Нет обязательной таблицы") from error
    return records


def basket(values):
    """Одна строка из 16 совместных доходностей, доля каждой 5%"""
    require(len(values) == WIDTH, "basket/size", "Нужны все 16 исходов одной строки")
    return sum(values) * WEIGHT


@dataclass(frozen=True)
class Distribution:
    values: tuple[Fraction, ...]
    center: Fraction
    half_spread: Fraction

    @classmethod
    def from_values(cls, values):
        original = tuple(values)
        n = len(original)
        require(n > 0, "distribution/rows", "Пустое распределение")
        # Упорядочиваем скалярные результаты корзины после свертывания совместных строк
        ordered = sorted(original)
        spread = Fraction(sum((2 * i - n + 1) * x for i, x in enumerate(ordered)), n * n)
        direct = Fraction(sum(abs(x - y) for x in original for y in original), 2 * n * n)
        require(spread == direct, "distribution/crps", "Два разложения разброса расходятся")
        return cls(original, Fraction(sum(original), n), spread)

    def distance(self, observed):
        return Fraction(sum(abs(x - observed) for x in self.values), len(self.values))

    def score(self, observed):
        return self.distance(observed) - self.half_spread

    def rank(self, observed):
        below = sum(x < observed for x in self.values)
        equal = sum(x == observed for x in self.values)
        return below, equal, len(self.values) - below - equal


def delta_at(h, b, point):
    return b.score(point) - h.score(point)


def extrema(h, b, lower):
    """На каждом отрезке между известными узлами разность аффинна"""
    points = {lower}
    points.update(x for x in (*h.values, *b.values) if x >= lower)
    evaluated = [(point, delta_at(h, b, point)) for point in sorted(points)]
    arglo, lo = min(evaluated, key=lambda x: (x[1], x[0]))
    arghi, hi = max(evaluated, key=lambda x: (x[1], -x[0]))
    tail, last = evaluated[-1]
    require(last == delta_at(h, b, tail + 1), "bounds/tail", "Правый хвост разности не постоянен")
    return {"lower_z": lower, "lo": lo, "hi": hi, "arglo": arglo, "arghi": arghi,
            "tail_from_z": tail, "tail_delta": last, "nodes": len(points)}


def read_matrix(path, ids):
    values = []
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream)
            require(next(reader, None) == ids, path.name, "Порядок столбцов расходится с ordinal")
            for number, line in enumerate(reader, 1):
                key = f"{path.name}/{number}"
                require(len(line) == WIDTH, key, "Строка не содержит 16 выпусков")
                row = [exact(v, f"{key}/{sid}") for v, sid in zip(line, ids, strict=True)]
                require(min(row) >= -1, key, "Сценарий нарушает нижнюю границу доходности акции")
                values.append(basket(row))
    except FileNotFoundError as error:
        raise EvidenceError(path.name, "Нет совместной матрицы separate") from error
    require(len(values) == SCENARIOS, path.name, "Ожидаются 60 совместных строк")
    return Distribution.from_values(values)


def read_forecasts(path, panel):
    forecasts = indexed(path, ("signal", "method", "security_id"),
                        ("ordinal", "q05", "q50", "q95", "last_train_exit", "release_at_utc", "status"))
    expected = {(s, method, sid) for s, sid in panel for method in METHODS.values()}
    conflicts = forecasts.keys() ^ expected
    require(not conflicts, "forecasts.csv/" + "/".join(min(conflicts, default=("keys",))),
            "Выборка прогнозов расходится с панелью")
    latest = defaultdict(set)
    for (signal, method, sid), row in forecasts.items():
        key = f"forecasts.csv/{signal}/{method}/{sid}"
        require(row["status"] == "PASS", key, "Сохраненный прогноз не прошел проверку")
        exit_date = iso(row["last_train_exit"], key + "/last_train_exit")
        require(exit_date < signal, key + "/last_train_exit", "Последний выход обучения пересек сигнал")
        latest[signal].add(exit_date)
        require(integer(row["ordinal"], key + "/ordinal") == integer(panel[signal, sid]["ordinal"], key + "/panel"),
                key + "/ordinal", "Порядок выпуска различается в прогнозе и панели")
        q05, q50, q95 = (exact(row.get(q), f"{key}/{q}") for q in ("q05", "q50", "q95"))
        require(-1 <= q05 <= q50 <= q95, key, "Квантили не упорядочены или нарушают нижнюю границу")
    for signal, exits in latest.items():
        require(len(exits) == 1, f"forecasts.csv/{signal}/last_train_exit", "У методов разные границы обучения")
    return {signal: next(iter(exits)) for signal, exits in latest.items()}


def schedule(panel):
    groups = defaultdict(list)
    for (signal, sid), row in panel.items():
        iso(signal, f"panel.csv/{signal}/{sid}/signal")
        groups[signal].append(row)
    ordered = []
    for signal, group in sorted(groups.items()):
        key = f"panel.csv/{signal}"
        group.sort(key=lambda r: integer(r["ordinal"], key + "/ordinal"))
        require([integer(r["ordinal"], key + "/ordinal") for r in group] == list(range(1, WIDTH + 1)),
                key + "/ordinal", "Ожидаются 16 последовательных позиций")
        dates = {(r["entry"], r["end"], r["exit"]) for r in group}
        require(len(dates) == 1, key, "У выпусков различаются границы окна")
        entry, end, exit_date = dates.pop()
        iso(entry, key + "/entry")
        iso(end, key + "/end")
        require(signal < entry <= end, key, "Даты сигнала, входа и конца месяца перепутаны")
        incomplete = exit_date == UNKNOWN
        statuses = {r["status"] for r in group}
        if incomplete:
            require(statuses == {"INCOMPLETE"}, key, "У незавершенного окна неверный статус")
        else:
            require(end < iso(exit_date, key + "/exit") and statuses <= {"CONDITIONAL", UNKNOWN},
                    key, "У завершенного окна неверный выход или статус")
        ordered.append((signal, entry, exit_date, group))
    require(bool(ordered), "panel.csv", "Панель пуста")
    for (_, _, exit_date, prior), (signal, entry, _, current) in zip(ordered, ordered[1:]):
        require(exit_date == entry, f"panel.csv/{signal}/entry", "Вход не совпал с предыдущим выходом")
        next_entry = {r["security_id"]: r["entry_usd"] for r in current}
        for row in prior:
            sid = row["security_id"]
            exit_price, entry_price = row["exit_usd"], next_entry.get(sid, UNKNOWN)
            if exit_price != UNKNOWN and entry_price != UNKNOWN:
                key = f"panel.csv/{signal}/{sid}/junction"
                require(exact(exit_price, key) == exact(entry_price, key), key, "Две версии одной цены на стыке окон")
    require(ordered[-1][2] == UNKNOWN, f"panel.csv/{ordered[-1][0]}/exit", "Последнее окно требует следующего сигнала")
    return ordered


def validate_actions(panel, events, gaps):
    rights, issues = defaultdict(Fraction), defaultdict(dict)
    blocked = defaultdict(list)
    for (signal, sid, when, kind), row in gaps.items():
        key = f"gaps.csv/{signal}/{sid}/{when}/{kind}"
        require((signal, sid) in panel and bool(row["reason"]), key, "Причина без ключа в панели")
        p = panel[signal, sid]
        iso(when, key)
        limit = p["end"] if p["exit"] == UNKNOWN else p["exit"]
        require(p["entry"] <= when <= limit, key, "Причина за пределами окна")
        issues[signal, sid].setdefault(when, {})[kind] = row["reason"]
    for (signal, sid, when), row in events.items():
        key = f"events.csv/{signal}/{sid}/{when}"
        require((signal, sid) in panel, key, "Событие отсутствует в сигнальной панели")
        p = panel[signal, sid]
        iso(when, key)
        limit = p["end"] if p["exit"] == UNKNOWN else p["exit"]
        require(p["entry"] <= when <= limit, key, "Событие за пределами окна")
        boundary = "ENTRY" if when == p["entry"] else "EXIT" if when == p["exit"] else "INSIDE"
        require(row["boundary"] == boundary and row["event_type"] == "dividends", key, "Не совпала граница или тип права")
        if boundary != "ENTRY":
            if row["usability"] == "CONDITIONAL":
                rate = exact(row["rate_usd"], key + "/rate_usd")
                require(rate >= 0, key, "Отрицательная ставка права")
                rights[signal, sid] += rate
            else:
                require(row["usability"] in ("STOP", UNKNOWN) and row["rate_usd"] == UNKNOWN,
                        key, "Неподтвержденному праву задана ставка")
                blocked[signal, sid].append({"key": key, "status": row["usability"]})
    for key, row in panel.items():
        label = "panel.csv/" + "/".join(key)
        known = exact(row["known_rights_usd"], label + "/known_rights_usd")
        require(known == rights[key], label, "Сумма известных прав не совпала с событиями после входа")
        kinds = {kind for reasons in issues[key].values() for kind in reasons}
        recorded = set() if row["missing"] == "NONE" else set(row["missing"].split("|"))
        require(kinds == recorded, label, "Причины и отметки панели расходятся")
        if row["status"] == "CONDITIONAL":
            require(not (kinds or key in blocked), label, "Условному исходу препятствуют пропуски")
        if row["status"] == UNKNOWN:
            require(bool(kinds or key in blocked), label, "Неизвестный исход не объяснен")
    return rights, issues, blocked


def realized(row, rights):
    if row["status"] != "CONDITIONAL":
        return None
    key = f"panel.csv/{row['signal']}/{row['security_id']}"
    entry, exit_price = (exact(row[k], f"{key}/{k}") for k in ("entry_usd", "exit_usd"))
    require(entry > 0 and exit_price >= 0 and rights >= 0, key, "Недопустимая цена или ставка")
    return (exit_price - entry + rights) / entry


def diagnostics(h, b, point):
    diag = {}
    for label, model in (("h", h), ("b", b)):
        below, equal, above = model.rank(point)
        n = len(model.values)
        diag.update({
            f"{label}_bp": model.score(point) * BP, f"{label}_distance_bp": model.distance(point) * BP,
            f"{label}_half_spread_bp": model.half_spread * BP, f"{label}_mean_error_bp": (model.center - point) * BP,
            f"{label}_below": below, f"{label}_equal": equal, f"{label}_above": above,
            f"{label}_cdf_left": Fraction(below, n), f"{label}_cdf_right": Fraction(below + equal, n),
        })
    diag["delta_distance_bp"] = diag["b_distance_bp"] - diag["h_distance_bp"]
    diag["delta_spread_credit_bp"] = diag["h_half_spread_bp"] - diag["b_half_spread_bp"]
    diag["delta_bp"] = diag["b_bp"] - diag["h_bp"]
    require(diag["delta_bp"] == diag["delta_distance_bp"] + diag["delta_spread_credit_bp"],
            "crps/delta", "Разность оценок не совпала с суммой компонент")
    return diag


def analyze(observations, forecasts, matrices):
    """Сохраняет невычислимые исходы явно, а полные корзины оценивает точно"""
    rows, scenarios, bounds, details = [], [], [], []
    try:
        panel = indexed(observations / "panel.csv", ("signal", "security_id"),
                        ("ordinal", "entry", "exit", "end", "entry_usd", "exit_usd",
                         "known_rights_usd", "missing", "status"))
        rights_input = indexed(observations / "events.csv", ("signal", "security_id", "date"),
                               ("boundary", "event_type", "usability", "rate_usd"))
        gaps = indexed(observations / "gaps.csv", ("signal", "security_id", "date", "kind"), ("reason",))
        latest = read_forecasts(forecasts, panel)
        rights, gaps_by_asset, blocked = validate_actions(panel, rights_input, gaps)
        for signal, entry, exit_date, group in schedule(panel):
            values = [realized(r, rights[signal, r["security_id"]]) for r in group]
            observed = sum(x is not None for x in values)
            row = {
                "signal": signal, "status": "CONDITIONAL" if observed == WIDTH else UNKNOWN, "observed": observed,
                "z": UNKNOWN, "h_bp": UNKNOWN, "b_bp": UNKNOWN, "delta_bp": UNKNOWN,
                "lo_bp": UNKNOWN, "hi_bp": UNKNOWN, "entry": entry, "exit": exit_date, "last_train_exit": latest[signal],
                "z_exact": UNKNOWN, "tight_lo_bp": UNKNOWN, "tight_hi_bp": UNKNOWN,
            }
            if exit_date == UNKNOWN:
                rows.append({**row, "status": "INCOMPLETE"})
                details.append({"key": f"panel.csv/{signal}/exit", "status": "INCOMPLETE",
                                "reason": "Нет следующей календарной границы",
                                "source_events": [issue for r in group for issue in blocked.get((signal, r["security_id"]), [])]})
                continue
            ids = [r["security_id"] for r in group]
            model = {k: read_matrix(matrices / f"{signal}_{v}_separate.csv", ids) for k, v in METHODS.items()}
            h, b = model["H"], model["B"]
            row.update(h_mean=h.center, b_mean=b.center, h_half_spread_bp=h.half_spread * BP,
                       b_half_spread_bp=b.half_spread * BP, h_min=min(h.values), h_max=max(h.values),
                       b_min=min(b.values), b_max=max(b.values))
            for n, (x, y) in enumerate(zip(h.values, b.values, strict=True), 1):
                scenarios.append({"signal": signal, "scenario": n, "h": x, "b": y,
                                  "h_exact": str(x), "b_exact": str(y)})
            if observed == WIDTH:
                z = basket(values)
                scores = diagnostics(h, b, z)
                net = scores["delta_bp"]
                rows.append({**row, **scores, "z": z, "z_exact": str(z), "lo_bp": net, "hi_bp": net,
                             "tight_lo_bp": net, "tight_hi_bp": net})
                continue
            require(observed == WIDTH - 1, f"panel.csv/{signal}/missing", "Ожидается ровно один неизвестный выпуск")
            missing = ids[values.index(None)]
            fixed_sum = sum(x for x in values if x is not None)
            tight_floor = WEIGHT * (fixed_sum - 1)
            require(tight_floor >= FLOOR, f"bounds/{signal}/lower", "У известных выпусков нарушена неотрицательность")
            wide, tight = extrema(h, b, FLOOR), extrema(h, b, tight_floor)
            require(wide["lo"] <= tight["lo"] <= tight["hi"] <= wide["hi"],
                    f"bounds/{signal}", "Более узкая область дала более широкие границы")
            for name, result in (("conservative", wide), ("tight", tight)):
                for side in ("lo", "hi"):
                    z = result["arg" + side]
                    y = z / WEIGHT - fixed_sum
                    landed = delta_at(h, b, z)
                    require(landed == result[side] and (name != "tight" or y >= -1),
                            f"bounds/{signal}/{name}/{side}", "Граница не подтверждена аргументом")
                    bounds.append({
                        "signal": signal, "security_id": missing, "domain": name, "side": side,
                        "observed_y_sum": fixed_sum, "z_min": result["lower_z"], "z_witness": z,
                        "z_witness_exact": str(z), "missing_y_witness": y, "missing_y_witness_exact": str(y),
                        "missing_y_ge_minus_one": y >= -1, "h_bp": h.score(z) * BP, "b_bp": b.score(z) * BP,
                        "delta_bp": landed * BP, "delta_bp_exact": str(landed * BP), "nodes": result["nodes"],
                        "tail_from_z": result["tail_from_z"], "tail_delta_bp": result["tail_delta"] * BP,
                    })
            details.append({"key": f"panel.csv/{signal}/{missing}", "status": UNKNOWN,
                            "first_gap": min(gaps_by_asset[signal, missing], default=UNKNOWN),
                            "gaps": gaps_by_asset[signal, missing], "source_events": blocked.get((signal, missing), [])})
            rows.append({**row, "lo_bp": wide["lo"] * BP, "hi_bp": wide["hi"] * BP,
                         "tight_lo_bp": tight["lo"] * BP, "tight_hi_bp": tight["hi"] * BP,
                         "conservative_z_min": FLOOR, "tight_z_min": tight_floor, "missing_security_id": missing})
    except EvidenceError as error:
        return {"status": "STOP", "issues": [error.issue], "rows": rows, "details": details,
                "scenarios": scenarios, "bounds": bounds}
    return {"status": "OK", "rows": rows, "scenarios": scenarios, "bounds": bounds,
            "details": details, "last_train_exit": latest}
