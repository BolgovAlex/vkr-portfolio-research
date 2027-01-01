"""Искусственный пример временной оплаты с возобновлением из JSON"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import State, pay, settle, start


def _packet(state, cash_share, payment, sales, growth):
    need, pending = pay(state, cash_share, 0.8,
                        dict(A=1.0, payment=payment, proceeds=sales), rho=0)
    values = {
        "cash_before_purchase": round(state.cash, 2),
        "outside_before": round(state.outside, 2),
        "purchase_payment": round(state.invested * payment, 2),
        "bridge_needed": round(need, 2),
    }
    if pending is None:
        return state, dict(values, status="STOP", purchases=0, settlement=0)
    closing = settle(pending, growth)
    return closing, dict(
        values,
        status="PAID",
        bridge_used=round(pending.used, 2),
        claim_before_settlement=round(pending.claim, 2),
        available_after_purchase=round(pending.available, 2),
        stock_after_purchase=round(pending.stock, 2),
        nav_with_claim=round(pending.nav, 2),
        bridge_returned=round(pending.used, 2),
        book_cash_next=round(closing.cash, 2),
        outside_next=round(closing.outside, 2),
        stock_at_close=round(closing.stock, 2),
        nav_at_close=round(closing.nav, 2),
    )


def checkpoint():
    initial, first = _packet(start(50), 1.0, 0.8, 0.0, 2.0)
    state, second = _packet(initial, 0.1, 0.50, 0.60, 1.25)
    return state, [first, second]


def resume(saved):
    state = State(**saved)
    _, paid = _packet(state, 0.16, 0.56, 0.60, 1.0)
    same, stop = _packet(state, 0.16, 0.57, 0.61, None)
    if same != state:
        raise ValueError("Отказ изменил сохраненный счет")
    return {"at_boundary": paid, "above_boundary": stop}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--save", type=Path, help="Сохранить искусственное состояние после двух пакетов")
    files.add_argument("--resume", type=Path, help="Воспроизвести переход из сохраненного JSON")
    args = parser.parse_args()
    if args.resume is not None:
        saved = json.loads(args.resume.read_text(encoding="utf-8"))
        report = {"scope": "TEST", "resumed": resume(saved)}
    else:
        state, steps = checkpoint()
        saved = json.dumps(asdict(state), allow_nan=False)
        if args.save is not None:
            with args.save.open("x", encoding="utf-8") as file:
                file.write(saved + "\n")
        report = {"scope": "TEST", "steps": steps, "resumed": resume(json.loads(saved))}
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
