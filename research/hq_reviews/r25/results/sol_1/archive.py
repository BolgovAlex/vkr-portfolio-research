"""Сравнение отметок и сохраненных решений на двух сигналах"""

from datetime import datetime
from fractions import Fraction
import json

from marks import Failure, HQ, as_decimal, index, issue, read_csv, require


PILOT = HQ / "pilot/nominal"
EARLY = ("2019-12-31", "2020-01-31")
MODELS = ("H", "B", "M")
CASES = ("once/exact", "once/binary64", "separate/exact", "separate/binary64")
PILOT_KEY = ("model", "signal", "security_id")


def r21_path(signal):
    return f"research/hq_reviews/r21/market/{signal}/marks.csv"


def pilot_path(model):
    return PILOT / model / "signals.csv"


def decision_path(signal):
    return PILOT / "decisions" / f"M_{signal}"


def compare_mark(row, mark):
    require(mark is not None, "нет годового ключа")
    require(mark["admission"] == "CONDITIONAL", "нет допустимой годовой отметки", "UNKNOWN")
    require(as_decimal(row["mark_usd"], "архивной цены") == as_decimal(mark["mark_usd"], "годовой цены"),
            "цена отличается от годовой отметки")


def check_r21(root, signal, annual):
    path = r21_path(signal)
    archived = index(read_csv(root / path), "signal", "security_id")
    expected = {(signal, sid) for sid in annual}
    issues, matches = [], 0
    for key in sorted(archived.keys() | expected):
        day, sid = key
        row, mark = archived.get(key), annual.get(sid) if day == signal else None
        try:
            require(row is not None, "нет отметки в срезе R21", "UNKNOWN")
            compare_mark(row, mark)
            require(row["active"] == mark["active"] and row["next_session"] == mark["next_session"],
                    "активность или следующая сессия отличается от R21")
            require(datetime.fromisoformat(row["signal_at_utc"]) == datetime.fromisoformat(mark["signal_at_utc"]),
                    "время решения отличается от R21")
        except Failure as err:
            issues.append(issue(path, err, day, sid))
        else:
            matches += 1
    return matches, issues


def check_pilot(saved, model, prior, annual):
    path = pilot_path(model)
    positions = {key: row for key, row in prior.items() if key[0] == model}
    issues, matches = [], 0
    for key in sorted(saved.keys() | positions.keys()):
        _, signal, sid = key
        row, position = saved.get(key), positions.get(key)
        try:
            require(key[0] == model and signal in EARLY, "посторонний ключ короткого опыта")
            require(row is not None and position is not None, "нет строки сигнала или позиции", "UNKNOWN")
            mark = annual.get(signal, {}).get(sid)
            compare_mark(row, mark)
            compare_mark(position, mark)
            held, target, raw, sent = (int(row[name]) for name in ("held_shares", "target", "raw", "sent"))
            require(held == int(position["held_shares"]) and held >= 0 and target >= 0,
                    "исходный остаток или цель расходится с архивом")
            require(raw == target - held, "изменение количества отличается от цели и остатка")
            if mark["active"] == "0":
                require(held > 0 and mark["possible_prior_holding"] and target == 0 and sent == raw == -held,
                        "для выхода нужен прежний положительный остаток и нулевая цель")
        except Failure as err:
            issues.append(issue(path, err, signal, sid, model))
        else:
            matches += 1

    for signal in EARLY:
        for sid, mark in annual.get(signal, {}).items():
            if mark["active"] == "1" and (model, signal, sid) not in saved:
                issues.append(issue(path, Failure("нет активного выпуска в книге", "UNKNOWN"), signal, sid, model))
    return matches, issues


def hold_quantity(rows, panel, nav):
    qty = int(rows["held_shares"])
    require(qty > 0 and int(rows["target"]) == qty and int(rows["raw"]) == int(rows["sent"]) == 0
            and not rows["limit_usd"], "HOLD изменил остаток или создал подачу")
    current = qty * Fraction(rows["mark_usd"]) / nav
    sid = rows["security_id"]
    for name in CASES:
        certificate = panel[name]["proof"]
        record = certificate["positions"][sid]
        expected = Fraction(float(current)) if name.endswith("/binary64") else current
        require(record["classification"] == "hold_interior" and record["face_label"] == "hold"
                and Fraction(record["weight"]) == Fraction(record["current"]) == expected,
                f"{name}: нет строгого удержания исходной доли")
        left, right, slack = (Fraction(record[key]) for key in ("hold_slack_left", "hold_slack_right", "hold_slack"))
        half, residual = Fraction(certificate["half_width"]), Fraction(record["residual"])
        require(slack == min(left, right) == half - abs(residual) > 0 and left + right == 2 * half,
                f"{name}: запас удержания не подтвержден")
    return qty


def check_case_roster(case, ids, active):
    labels = case["labels"]
    positions = case["proof"]["positions"]
    require(len(labels) == 16 and positions.keys() == ids and labels.keys() <= ids,
            "состав меток и позиций сертификата отличается от пакета")
    require(active is None or labels.keys() == active, "состав активных меток отличается от сетки")
    exits = ids - labels.keys()
    require(all(positions[sid]["face_label"] == label for sid, label in labels.items()),
            "метка грани расходится с позицией")
    require(all(positions[sid]["classification"] == "exit" and Fraction(positions[sid]["weight"]) == 0
                for sid in exits), "неактивная позиция должна выйти в ноль")


def check_hold(root, signal, saved, states, active):
    folder = decision_path(signal)
    controls = index(read_csv(root / folder / "targets.csv"), *PILOT_KEY)
    rows = {key: row for key, row in saved.items() if key[:2] == ("M", signal)}
    require(controls.keys() == rows.keys() and rows, "ключи целей M отличаются от книги")
    ids = {key[2] for key in rows}
    source = json.loads((root / folder / "certificates.json").read_bytes())
    require(source.get("status") == "PASS", "нет принятого архива сертификатов M", "UNKNOWN")
    require((source["model"], source["signal"]) == ("M", signal), "сертификат другого пакета")
    panel = source["cases"]
    require(set(panel) == set(CASES), "нет четырех представлений сертификата", "UNKNOWN")
    for name, case in panel.items():
        proof = case["proof"]
        require(proof.get("status") == "CERTIFIED" and not proof.get("errors"),
                f"{name}: нет принятого строгого сертификата", "UNKNOWN")
        try:
            check_case_roster(case, ids, active)
        except Failure as err:
            raise Failure(f"{name}: {err}") from err
    nav = Fraction(states["M", signal]["nav_usd"])
    require(nav > 0, "неположительный NAV на сигнале")
    holds, issues = [], []
    for key, row in rows.items():
        sid = key[2]
        target = controls[key]
        try:
            require((target["rule_status"], int(target["target_shares"])) == (row["rule"], int(row["target"])),
                    "сохраненная цель M отличается от строки сигнала")
            proven_hold = int(row["held_shares"]) > 0 and all(
                panel[name]["proof"]["positions"][sid]["classification"] == "hold_interior" for name in CASES)
            require((row["rule"] == "HOLD") == proven_hold, "признак HOLD расходится с сертификатами")
            if proven_hold:
                holds.append(dict(signal=signal, security_id=sid, held_shares=hold_quantity(row, panel, nav),
                                  certified_cases=len(CASES)))
        except Failure as err:
            issues.append(issue(folder, err, signal, sid, "M"))
    return holds, issues
