"""Один сохраненный этап TEST на входе пяти разделов программы"""

from pathlib import Path
from r184.feed import read, exact, require, integer, CENT, USD, FEE_BP
from r184.acceptance import app as engine
from r185 import feed as previous
from r185.acceptance import report
from r199.acceptance import app as guard

HERE = Path(__file__).resolve().parent
MODELS = previous.MODELS
MODES = previous.MODES
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
RADIUS = 100
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        *previous.source.INPUTS,
        *(f"r{i}/feed.py" for i in (184, 185, 198, 199)),
        *(
            f"r{i}/results/{role}/api.py"
            for i in (184, 185, 198, 199)
            for role in ROLES
        ),
        "r184/shared/open.json",
        "r184/acceptance/app.py",
        "r185/acceptance/report.py",
        *(f"r185/shared/{step}.json" for step in ("plan", "sales", "buys", "close")),
        "r198/acceptance/app.py",
        "r199/acceptance/app.py",
    )
)


def protection(state):
    """Исключить документы после продаж из выбора и идентификатора ответа"""
    if "sales" not in state:
        return None
    prefix = {
        k: state[k]
        for k in ("book", "model", "scores", "choices", "sales", "decision_id")
        if k in state
    }
    require(engine.stage(prefix) == "buys", "этап")
    return guard.protect(guard.feed.extract(prefix), RADIUS, engine.digest(prefix))


def frame(state):
    """Текущее положение и отдельное предложение при радиусе 1%"""
    base = report.collect(state)
    return dict(base, protection=protection(state))


def sample(model, mode, phase):
    require(model in MODELS and phase in ("plan", "sales", "buys", "close"), "пример")
    if phase == "plan":
        require(mode is None, "режим до продаж")
        return previous.plan(model)
    if mode != "guard":
        return {
            "sales": previous.sold,
            "buys": previous.traded,
            "close": previous.closed,
        }[phase](model, mode)
    require(phase in ("buys", "close"), "ответ по защищенным покупкам")
    state = previous.sold(model, "full")
    for step in ("buys", "close"):
        states = read(HERE / "shared" / (step + ".json"))
        exact(states, MODELS)
        state = engine.advance(state, states[model])
        if phase == step:
            return state


def cases():
    for m in MODELS:
        plan = sample(m, None, "plan")
        yield f"{m}/plan", plan, frame(plan)
        for mode in (*MODES, "guard"):
            for phase in ("sales", "buys", "close"):
                if mode == "guard" and phase == "sales":
                    continue
                state = sample(m, mode, phase)
                yield f"{m}/{mode}/{phase}", state, frame(state)


def validate_panel(p):
    """Единый формат численных пояснений для автономного отчета"""
    exact(
        p, ("status", "title", "summary", "metrics", "columns", "rows", "note", "facts")
    )
    require(p["status"] in ("PASS", "STOP", "UNKNOWN"), "статус")

    def text(t):
        require(type(t) is str and bool(t.strip()), "пустая подпись")

    for k in ("title", "summary", "note"):
        text(p[k])
    metrics = p["metrics"]
    require(type(metrics) is list and len(metrics) <= 4, "показатели")
    for pair in metrics:
        require(type(pair) is list and len(pair) == 2, "подпись и значение")
        for value in pair:
            text(value)
    columns, rows = p["columns"], p["rows"]
    require(
        type(columns) is list
        and type(rows) is list
        and len(columns) <= 7
        and (columns or not rows),
        "столбцы",
    )
    for col in columns:
        text(col)
    for row in rows:
        require(type(row) is list and len(row) == len(columns), "строка")
        for value in row:
            text(value)
    require(type(p["facts"]) is dict, "числа")
    return p
