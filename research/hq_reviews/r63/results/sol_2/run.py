from argparse import ArgumentParser
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import verify_journal
from synthetic import A, B, EXIT, SCOPE, DAYS, event, simulate, windows


BASE = "b39739e74720a76465a966dc9273f1973b9159bd"
PINS = {"research/hq_reviews/r59/results/sol_2/adapter.py",
        "research/hq_reviews/r58/CONTRACT.md", "research/hq_reviews/r63/CONTRACT.md"}
REAL_STATUS = {"source_revision": BASE, "scope": SCOPE, "new_market_controls": "NOT_GRANTED",
               "market_comparison": "UNKNOWN", "market_execution": "UNKNOWN",
               "prior_attempt_exhausted": True, "prior_attempt_last_common": "2020-04-30",
               "prior_attempt_transitions_per_book": 83, "strict_transition_2020_03_02": "STOP",
               "S09-M2": "STOP", "new_optimizer_invocations": 0, "new_market_walks": 0}
CASES = (
    ("E", "required_exit", "STOP"), ("E", "price_gap", "UNKNOWN"), ("C", "incomplete", "UNKNOWN"),
    ("E", "missing_exit_in_packet", "STOP"), ("E", "delete_order_and_fill", "STOP"),
    ("C", "foreign_account", "STOP"),
)


class Failure(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}
        self.status = status


def check_pins(repo):
    files = {}
    for row in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        pin, name = row.split()
        if name in files or name not in PINS:
            raise Failure(name, "Путь отсутствует в описи роли или повторен")
        try:
            actual = sha256((repo / name).read_bytes()).hexdigest()
        except FileNotFoundError as error:
            raise Failure(name, "Закрепленный вход отсутствует", "UNKNOWN") from error
        if pin != actual:
            raise Failure(name, "Изменился SHA-256 входа")
        files[name] = pin
    if files.keys() != PINS:
        raise Failure("inputs.sha256", "Неполная опись роли")


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def full_controls():
    plan = windows()
    full, toys = {}, {}
    for model in ("C", "E"):
        result, toy = simulate(model, plan)
        assert result["status"] == "OK" and (result["decisions"], result["transitions"]) == (12, 252), result
        assert len(toy.log) == 264
        full[model] = {**result, "journal_rows": len(toy.log),
                       "empty_packets": sum(r["kind"] == "decision" and not r["packet"]["orders"] for r in toy.log),
                       "verified_continuity": True}
        toys[model] = toy
    c, e = toys["C"], toys["E"]
    assert full["C"]["empty_packets"] == 12 and full["E"]["empty_packets"] == 9
    assert full["C"]["journal_sha256"] != full["E"]["journal_sha256"]
    for entry in c.log:
        if entry["kind"] == "session":
            account = entry["response"]["advance"]["account"]
            assert account["cash_micro"] == account["nav_micro"] == 100_000_000_000
            assert not (account["stock"] or account["rights"] or account["unsettled"] or entry["request"]["orders"])
    second = event(e, "session", e.execution[1])
    by_id = {r["security_id"]: r for r in second["response"]["market"]["fills"]}
    assert by_id[A]["filled"] == 5 and by_id[B]["filled"] == 0
    assert second["response"]["advance"]["earned_micro"] == second["response"]["advance"]["paid_micro"] == 20_000_000
    assert second["request"]["account"]["stock"][A] == 40
    third = event(e, "session", e.execution[2])
    outgoing = third["response"]["advance"]["account"]
    assert EXIT not in outgoing["stock"] and outgoing["unsettled"][0]["amount_micro"] == 1_559_532_000
    settlement_index = DAYS.index(e.execution[2]) + 2
    boundaries = [("buy_again_and_pay", e.execution[1]), ("sale", e.execution[2]),
                  ("t2", DAYS[settlement_index]), ("release", DAYS[settlement_index + 1])]
    cash = []
    for stage, day in boundaries:
        record = event(e, "session", day)["response"]["advance"]["account"]
        cash.append({"stage": stage, "date": day, "cash_micro": record["cash_micro"], "nav_micro": record["nav_micro"],
                     "pending_micro": sum(r["amount_micro"] for r in record["unsettled"]),
                     "rights_micro": sum(r["amount_micro"] for r in record["rights"])})
    assert cash[2]["pending_micro"] == 1_559_532_000 and cash[3]["pending_micro"] == 0
    assert cash[3]["cash_micro"] - cash[2]["cash_micro"] == 1_559_532_000
    assert cash[1]["nav_micro"] == cash[2]["nav_micro"] == cash[3]["nav_micro"]
    return {"scope": SCOPE, "books": full, "calendar": {"signals": 12, "transitions": 252}}, cash


def small_control():
    plan = windows((2, 2, 4))
    books = {}
    for model in ("E", "C"):
        result, toy = simulate(model, plan)
        assert result["status"] == "OK"
        books[model] = result, toy
    captures = {m: {"result": result, "journal": toy.log} for m, (result, toy) in books.items()}
    return {"scope": SCOPE, "windows": plan, "books": captures}, books


def diagnostics(example, books):
    plan = example["windows"]
    base, base_toy = books["E"]
    cases = {}
    for model, fault, status in CASES:
        stopped, toy = simulate(model, plan, fault)
        assert stopped["status"] == status and toy.log[-1]["kind"] == "stop", stopped
        cases[fault] = {"result": stopped, "phase": toy.log[-1]["phase"], "failed_date": toy.log[-1]["date"],
                        "last_callback": toy.calls[-1]}
    outgoing = cases["required_exit"]["result"]
    assert outgoing["last_common"] == base_toy.execution[2] and outgoing["account"]["stock"][EXIT] == 20
    assert cases["missing_exit_in_packet"]["last_callback"] == ("decision", base_toy.signals[2])
    shifted, shifted_toy = simulate("E", plan, "future_price")
    assert base_toy.log[0] == shifted_toy.log[0]
    delta = shifted["account"]["nav_micro"] - base["account"]["nav_micro"]
    assert delta == -400_120
    other = verify_journal("C", plan, base_toy.log, base["journal_sha256"])
    assert other["status"] == "STOP" and other["issues"][0]["key"] == "journal/1"
    partial, toy = simulate("E", windows((2, 2, 2)))
    assert partial["status"] == "OK" and partial["account"]["unsettled"][0]["amount_micro"] == 1_559_532_000
    assert partial["last_common"] < partial["account"]["unsettled"][0]["release"]
    return {"scope": SCOPE, "cases": cases,
            "future_price": {"first_packet_sha256": base_toy.log[0]["packet_sha256"],
                             "shifted_first_packet_sha256": shifted_toy.log[0]["packet_sha256"],
                             "first_execution_change_cents": 1, "final_nav_difference_micro": delta},
            "foreign_journal": other,
            "pending_at_short_end": {"status": partial["status"], "last_common": partial["last_common"],
                                     "pending": partial["account"]["unsettled"], "journal_sha256": partial["journal_sha256"]}}


def usd(micro, places=3):
    return f"{Decimal(micro) / 1_000_000:,.{places}f}".replace(",", " ").replace(".", ",")


def chapter(cash, controls):
    c = controls["books"]["C"]["account"]
    amount = cash[1]["pending_micro"]
    headings = ("Повторная покупка и выплата", "Продажа выбывшей позиции", "Закрытие T+2", "Следующее открытие")
    rows = ["| " + " | ".join((name, usd(r["cash_micro"]), usd(r["pending_micro"]), usd(r["nav_micro"]))) + " |"
            for name, r in zip(headings, cash, strict=True)]
    return "\n".join([
        "### Денежный контроль и контроль равных вложений",
        "",
        "Денежный контроль задает ориентир сохранения капитала при нулевой позиции и нулевой ставке на остаток. "
        "Контроль равных вложений задает одинаковые целевые суммы на активный выпуск при тех же правилах "
        "подачи, комиссии и расчета выручки. У каждого контроля свой счет с одинаковой начальной стоимостью",
        "",
        "Стоимость счета $V_t=K_t+X_t+D_t+U_t$ включает свободную кассу, акции, открытые права и выручку к расчету. "
        "Денежный контроль начинает с капитала в кассе. При нулевых покупках, начислениях, комиссиях и процентах "
        "$X_t=D_t=U_t=0$ и $K_t=K_{t-1}$, поэтому $V_t=V_{t-1}$. "
        f"По индукции контроль сохраняет начальные {usd(c['nav_micro'], 0)} USD на всех 252 переходах искусственного календаря. "
        "Каждое закрытие по-прежнему требует проверки календаря и полноты потока",
        "",
        "В искусственном примере контроль вложений получает заранее заданные пакеты. "
        "В день повторной покупки 5 акций право на 0,50 USD на акцию начисляется по входящему остатку 40 акций. "
        "В кассу после сделок поступают 20 USD. При выходе из другого выпуска после комиссии образуется "
        f"{usd(amount)} USD выручки к расчету",
        "",
        "| Событие | Свободная касса, USD | Выручка к расчету, USD | NAV, USD |",
        "| --- | ---: | ---: | ---: |",
        *rows,
        "",
        "При обязательной продаже 20 акций лимит 76,00 USD соблюдается по цене 78,00 USD. "
        "Цена 75,99 USD оставляет 20 акций и нулевую выручку. Закрытие счета известно, дальнейший путь контроля останавливается. "
        "Поэтому даже простое назначение равных долей зависит от возможности смены состава. "
        "В примере проверены проводки, календарь и независимость счетов. Рыночные результаты контролей и действительная глубина исполнения неизвестны",
        "",
    ])


def run(repo, out):
    out.mkdir(parents=True, exist_ok=False)
    code = 0
    try:
        check_pins(repo)
        controls, cash = full_controls()
        example, books = small_control()
        probes = diagnostics(example, books)
        write_json(out / "controls.json", controls)
        write_csv(out / "cash.csv", cash)
        write_json(out / "example.json", example)
        write_json(out / "diagnostics.json", probes)
        (out / "section.md").write_text(chapter(cash, controls), encoding="utf-8", newline="\n")
        report = {"status": "OK", "issues": [], "synthetic_books": ["E", "C"],
                  "synthetic_signals_per_book": 12, "synthetic_transitions_per_book": 252}
    except (Failure, OSError, ValueError, AssertionError, KeyError) as error:
        report = {"status": error.status if isinstance(error, Failure) else "STOP",
                  "issues": [error.issue if isinstance(error, Failure)
                             else {"key": "r63/sol_2", "reason": str(error) or type(error).__name__}]}
        code = 2
    write_json(out / "status.json", {**REAL_STATUS, **report})
    pins = [f"{sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out / "output.sha256").write_text("".join(pins), encoding="utf-8", newline="\n")
    return code


if __name__ == "__main__":
    args = ArgumentParser()
    args.add_argument("repo", type=Path)
    args.add_argument("out", type=Path)
    requested = args.parse_args()
    raise SystemExit(run(requested.repo.resolve(), requested.out.resolve()))
