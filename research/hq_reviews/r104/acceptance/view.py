"""Восемь экранов из общей сборки. Разметка карточки из модуля учета"""

from html import escape
from pathlib import Path


def examples(d):
    signals = list(d.rows("MOVING", "signal"))
    for name, title, model, changes in [
        ("m", "M / Март, продажа и покупка", "M", {}),
        ("h", "H / Март, тот же счет", "H", {}),
        ("b", "B / Март, тот же счет", "B", {}),
        ("no_buy", "M / Покупка за пределом", "M", {"price_b": 2061}),
        ("unknown_execution", "M / Нет цены исполнения", "M", {"price_b": None}),
        ("unknown_close", "M / Нет цены закрытия", "M", {"close_a": None}),
        ("now", "H / Деньги получены", "H", {}),
        ("wait", "H / Деньги задержаны", "H", {}),
    ]:
        credit = name in ("now", "wait")
        if credit:
            signal = signals[0]
            before = d.initial(signal, 20_000_000)
            before["claims"] = {"1996-12/B": 422_880_000}
        else:
            signal = signals[2]
            before = d.initial(signal, 90_000_000_000, (1000, 0))
        mode = "DELAY" if name == "wait" else "MOVING"
        ticket = d.plan(before, signal, model, mode)
        later = next(
            row for row in d.rows(mode, "later") if row["month"] == signal["month"]
        )
        later.update(changes)
        try:
            state, detail = d.post(ticket, later)
        except ValueError as exc:
            if name != "unknown_execution" or not str(exc).startswith(
                "UNKNOWN later/price"
            ):
                raise
            state = detail = None
        yield {
            "key": name,
            "title": title,
            "ticket": ticket,
            "before": before,
            "later": later,
            "state": state,
            "detail": detail,
            "modified": changes or credit or None,
        }


def render(d):
    screen = d.module("sol_2", "screen")
    template = (
        Path(screen.__file__)
        .with_name("demo_template.html")
        .read_text(encoding="utf-8")
    )
    cases = list(examples(d))
    options = "".join(
        f'<option value="{c["key"]}">{escape(c["title"])}</option>' for c in cases
    )
    panels = "".join(screen.panel(c, c["key"] == "m") for c in cases)
    content = template.replace("{{OPTIONS}}", options).replace("{{PANELS}}", panels)
    content = content.replace(
        "Цель, начисления и исполнения заданы тестовыми ответами",
        "Входы вымышлены. Цели, заявки, сделки и счет рассчитаны совместно",
    )
    content = content.replace(
        "</style>",
        """
    .controls {flex-wrap:wrap}
    #post {font:inherit; border:0; border-radius:8px; padding:10px 16px; background:#13675c; color:white; cursor:pointer}
    .planning .after, .planning .bridge, .planning .badge, .planning footer {display:none}
    .planning .phases {grid-template-columns: minmax(0, 620px)}
    .planning .period span {display:none}
    </style>""",
    )
    content = content.replace("<body>", '<body class="planning">').replace(
        "</select>",
        """</select>
      <button type="button" aria-expanded="false" id="post">Показать исполнение и счет</button>""",
    )
    page = content.replace(
        "function selectCase() {",
        """
    const toggle = document.querySelector("#post");
    function stage(planning) {
      document.body.classList.toggle("planning",planning);
      toggle.textContent = planning ? "Показать исполнение и счет" : "Оставить только заявку";
      toggle.setAttribute("aria-expanded",String(!planning));
    }
    toggle.addEventListener("click",()=>stage(!document.body.classList.contains("planning")));
    function selectCase() {
      stage(true);""",
    )
    return "\n".join(line.rstrip() for line in page.splitlines()) + "\n"
