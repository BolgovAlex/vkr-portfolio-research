"""Классификация продолжения условного пути R74"""


TOTAL = {"prefix": 22, "year": 252}
CONTINUE = frozenset(("OK", "ORDINARY_REFUSAL"))
LOCAL = frozenset(("REQUIRED_EXIT", "DEPENDENT_UNKNOWN"))
GLOBAL = frozenset(("SOURCE_CONFLICT", "PROOF_ERROR", "PREFIX_MISMATCH", "LEDGER_MISMATCH", "UNCLASSIFIED"))


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.response = {"status": status, "key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def process(request):
    """Вернуть действие для уже подтвержденного события"""
    try:
        require(isinstance(request, dict), "request", "Ожидается словарь")
        for field in ("op", "stage", "outcome", "completed"):
            require(request.get(field) is not None, field, "Нет обязательного поля", "UNKNOWN")
        require(request["op"] == "continuation", "op", "Ожидается операция continuation")
        stage, outcome, completed = (request[key] for key in ("stage", "outcome", "completed"))
        require(isinstance(stage, str) and stage in TOTAL, "stage", "Неизвестная стадия")
        require(type(completed) is int and 0 <= completed <= TOTAL[stage], "completed", "Неверное число сверенных переходов")
        require(isinstance(outcome, str) and outcome in CONTINUE | LOCAL | GLOBAL | {"CLOCK"},
                "outcome", "Событие отсутствует в контракте")
        if outcome in CONTINUE:
            action = "ACCEPT" if completed == TOTAL[stage] else "NEXT"
        elif outcome in LOCAL:
            action = "LOCAL_STOP"
        else:
            action = "TIME_STOP" if outcome == "CLOCK" else "GLOBAL_STOP"
        return {"status": "OK", "action": action, "skip_year": action == "LOCAL_STOP" and stage == "prefix",
                "retain_complete": action != "GLOBAL_STOP"}
    except Refusal as error:
        return error.response
