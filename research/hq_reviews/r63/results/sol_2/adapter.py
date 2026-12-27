from copy import deepcopy
from fractions import Fraction
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


HQ = Path(__file__).resolve().parents[3]
BOOKS = ("E", "C")
GENESIS = "0" * 64


@cache
def accounting():
    spec = spec_from_file_location("_r63_control_accounting", HQ / "r59/results/sol_2/adapter.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def schedule(model, windows, core):
    core.require(model in BOOKS, "model", "Нужна одна контрольная книга E или C")
    core.require(isinstance(windows, list) and bool(windows), "windows", "Нет окон контроля")
    expected, sessions, prior = [], [], None
    for row in windows:
        core.require(isinstance(row, dict) and row.keys() == {"signal", "days"},
                     "windows", "В окне нужны только сигнал и дни")
        signal, days = row["signal"], row["days"]
        core.require(core.day(signal) and (prior is None or signal == prior), "windows/signal",
                     "Сигнал должен совпадать с предыдущим закрытием")
        core.require(isinstance(days, list) and days and all(core.day(d) for d in days)
                     and days == sorted(set(days)) and signal < days[0], signal + "/days",
                     "Сессии должны идти по порядку после сигнала")
        expected.append(("decision", signal, signal, False))
        expected.extend(("session", when, signal, i == 0) for i, when in enumerate(days))
        sessions.extend(days)
        prior = days[-1]
    return expected, sessions


def decision_packet(core, model, answer, account, key):
    packet = core.checked_packet(answer, account, key)
    targets = packet["targets"]
    core.require(set(account["stock"]) <= targets.keys(), key + "/targets", "Положительный остаток отсутствует в целях")
    evidence = answer["evidence"]
    ratios = {}
    for field in ("capital_ratio", "turnover_ratio"):
        text = evidence.get(field)
        core.require(isinstance(text, str) and text, key + "/evidence/" + field,
                     "Нет точной доли в свидетельстве", "UNKNOWN")
        ratios[field] = Fraction(text)
    capital, turnover = ratios["capital_ratio"], ratios["turnover_ratio"]
    core.require(turnover >= 0 and capital > 0 and capital == 1 - Fraction(core.FEE_BP, 10_000) * turnover,
                 key + "/evidence", "Доли капитала и оборота расходятся с комиссией")
    if model == "C":
        core.require(turnover == 0 and all(t["shares"] == 0 for t in targets.values()), key + "/targets",
                     "Денежный контроль требует нулевых целей и оборота")
    return {**packet, "evidence": evidence}


def request_for(model, account, action, packet):
    kind, when, signal, first = action
    request = {"model": model, "signal": signal, "account": deepcopy(account)}
    if kind == "session":
        request.update(op="session", date=when, orders=deepcopy(packet["orders"]) if first else [])
    return request


def state(model, account, decisions, transitions, tip, *, status="OK", issues=None):
    return {"status": status, "issues": issues or [], "model": model, "account": deepcopy(account),
            "last_common": account["date"] if account is not None else None,
            "decisions": decisions, "transitions": transitions, "journal_sha256": tip}


class Trace:
    def __init__(self, core, model, save):
        self.core, self.model, self.save = core, model, save
        self.sequence, self.tip = 0, GENESIS
        self.locate(None, None, "windows", None)

    def locate(self, when, signal, phase, request):
        self.when, self.signal, self.phase, self.request = when, signal, phase, request
        self.key = f"{self.model}/{when}/{phase}" if when is not None else phase
        self.answer = None

    def call(self, callback):
        args = deepcopy(self.request)
        try:
            answer = callback(args)
        except Exception as error:
            answer = getattr(error, "answer", None)
            if not isinstance(answer, dict):
                raise self.core.Failure(self.key, f"{type(error).__name__}: {error}") from error
        self.answer = json.loads(canonical(answer))
        self.core.require(args == self.request, self.key + "/request", "Обработчик изменил переданный запрос")
        self.core.outcome(self.answer, self.key)
        return self.answer

    def write(self, kind, **details):
        row = {"kind": kind, "model": self.model, "date": self.when, "signal": self.signal,
               "sequence": self.sequence + 1, "previous_sha256": self.tip, "request": self.request,
               "response": self.answer, **details}
        pin = digest(row)
        stored = {**row, "sha256": pin}
        try:
            snapshot = deepcopy(stored)
            self.save(snapshot)
            self.core.require(snapshot == stored, self.key + "/save", "Журнал изменил снимок")
        except Exception as error:
            if isinstance(error, self.core.Failure):
                raise
            raise self.core.Failure(self.key + "/save", f"{type(error).__name__}: {error}") from error
        self.sequence += 1
        self.tip = pin


def walk(model, windows, decision, session, save):
    """Запускает один контроль с пустого собственного счета"""
    try:
        core = accounting()
    except (OSError, ImportError) as error:
        return state(model, None, 0, 0, GENESIS, status="UNKNOWN",
                     issues=[{"key": "accounting", "reason": type(error).__name__}])
    log = Trace(core, model, save)
    account = packet = None
    decisions = transitions = 0
    try:
        actions, dates = schedule(model, windows, core)
        session_days, horizon = set(dates), dates[-1]
        account = core.empty_account(model, actions[0][1])
        for action in actions:
            kind, when, signal, _ = action
            request = request_for(model, account, action, packet)
            log.locate(when, signal, kind, request)
            if kind == "decision":
                answer = log.call(decision)
                packet = decision_packet(core, model, answer, account, log.key)
                log.write("decision", packet=packet, packet_sha256=digest(packet))
                decisions += 1
                continue
            answer = log.call(session)
            closed, _ = core.checked_session(request, answer, {}, session_days, horizon, log.key)
            log.write("session")
            account = closed
            transitions += 1
            blocker = core.blocked_next(answer["advance"], f"{model}/{when}")
            if blocker is not None:
                log.phase = "continuation"
                raise blocker
    except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError) as error:
        failure = error if isinstance(error, core.Failure) else core.Failure(log.key, f"Неверная запись: {error}")
        report = state(model, account, decisions, transitions, log.tip, status=failure.status, issues=failure.issues)
        try:
            log.write("stop", phase=log.phase, last_common=report["last_common"], account=report["account"],
                      status=report["status"], issues=report["issues"])
        except core.Failure as write_error:
            return {**report, "status": "STOP", "issues": report["issues"] + write_error.issues}
        return {**report, "journal_sha256": log.tip}
    return state(model, account, decisions, transitions, log.tip)


def verify_journal(model, windows, records, expected_sha256):
    """Проверяет последовательность без обращения к поставщикам"""
    core = accounting()
    pos = decisions = transitions = 0
    account = packet = termination = blocker = None
    tip = GENESIS
    key = "journal"
    try:
        actions, dates = schedule(model, windows, core)
        session_days, horizon = set(dates), dates[-1]
        account = core.empty_account(model, actions[0][1])
        core.require(isinstance(records, list), key, "Ожидается список записей")
        for i, row in enumerate(records, 1):
            key = f"journal/{i}"
            core.require(isinstance(row, dict) and termination is None and row["model"] == model
                         and row["sequence"] == i and row["previous_sha256"] == tip,
                         key, "Запись другого счета, разрыв или строки после остановки")
            claimed = row["sha256"]
            core.require(claimed == digest({k: v for k, v in row.items() if k != "sha256"}), key, "Изменился хеш записи")
            kind = row["kind"]
            if kind == "stop":
                core.require(row["account"] == account and row["last_common"] == account["date"],
                             key + "/account", "Остановка расходится с последним полным счетом")
                core.require(row["status"] in ("STOP", "UNKNOWN"), key, "Неверный статус остановки")
                try:
                    core.outcome(row, key)
                except core.Failure as failure:
                    core.require(failure.issues == row["issues"], key, "Неверная причина остановки")
                    termination = failure
                core.require(termination is not None, key, "Нет подтвержденного статуса остановки")
                if blocker is not None:
                    prev = records[i - 2]
                    core.require(row["phase"] == "continuation" and row["issues"] == blocker.issues
                                 and (row["date"], row["signal"]) == (prev["date"], prev["signal"])
                                 and row["request"] == prev["request"] and row["response"] == prev["response"],
                                 key, "Потеряно препятствие после обязательного выхода")
                else:
                    core.require(pos < len(actions) and (row["phase"], row["date"], row["signal"]) == actions[pos][:3]
                                 and row["request"] == request_for(model, account, actions[pos], packet),
                                 key, "Остановка привязана к другой точке календаря")
            else:
                core.require(blocker is None and pos < len(actions) and (kind, row["date"], row["signal"]) == actions[pos][:3],
                             key, "Журнал расходится с последовательностью окон")
                request = request_for(model, account, actions[pos], packet)
                core.require(row["request"] == request, key + "/request", "Запрос расходится с собственным счетом или пакетом")
                core.outcome(row["response"], key)
                if kind == "decision":
                    packet = decision_packet(core, model, row["response"], account, key)
                    core.require(row["packet"] == packet and row["packet_sha256"] == digest(packet),
                                 key + "/packet", "Изменился сохраненный пакет")
                    decisions += 1
                else:
                    account, _ = core.checked_session(request, row["response"], {}, session_days, horizon, key)
                    blocker = core.blocked_next(row["response"]["advance"], f"{model}/{row['date']}")
                    transitions += 1
                pos += 1
            tip = claimed
        core.require(tip == expected_sha256, "journal/tip", "Конечный хеш расходится с квитанцией")
        core.require(termination is not None or (pos == len(actions) and blocker is None),
                     "journal/end", "Журнал прерван без записи остановки", "UNKNOWN")
        return {**state(model, account, decisions, transitions, tip),
                "walk_status": termination.status if termination else "OK"}
    except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError) as error:
        fault = error if isinstance(error, core.Failure) else core.Failure(key, f"Неверная запись: {error}")
        return state(model, account, decisions, transitions, tip, status=fault.status, issues=fault.issues)
