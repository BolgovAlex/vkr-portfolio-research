"""Сравнение с изолированной копией R58 на искусственных входах R73"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from adapter import CENT_MICRO, RATES, process


SOURCE = "r58/results/sol_4/adapter.py"
ASSEMBLER = "research/hq_reviews/r73/assemble.py"
SOURCES = "research/hq_reviews/r73/sources.sha256"
ASSEMBLER_PIN = "d5cee44711be2281c9bd7fe4aba8f598ad26db5708bf94270a836525fd6123b2"
SOURCES_PIN = "571a8d27e9768483700386b4309eccc36a4320c85482b25effca7117f6786e23"
LEGACY_PIN = "601cb1fb7a0a3bc8214ad9b8a887b6b20afd8270149b87e4d85d66d0afae121c"
MARK = 10_000
START_CASH = 1_050_500_000
RIGHT = 550_000
WELL_FUNDED = 2_000_000_000
SHARES = 10
ISSUE = "SYNTHETIC.ONE"
SIGNAL = "2030-01-03"
DAYS = ("2030-01-04", "2030-01-07", "2030-01-08", "2030-01-09")


@dataclass(frozen=True)
class Case:
    label: str
    sent: int
    limit: int
    price: int
    cash: int
    held: int = 0
    required_exit: bool = False
    absent_quote: bool = False
    literal_zero: bool = False
    expected_status: str = "OK"
    expected_reason: str = ""
    expected_filled: int | None = None


@contextmanager
def isolated_module(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("Недоступен закрепленный модуль")
    module = module_from_spec(spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fixture_request(case):
    day = DAYS[0]
    stock = {ISSUE: case.held} if case.held else {}
    marks = {ISSUE: MARK} if stock else {}
    quoted = f"{case.price // 100}.{case.price % 100:02d}"
    price = {
        "security_id": ISSUE, "signal": SIGNAL, "date": day, "admissible": "OK",
        "source_rows": "1", "unit": "USD", "source_status": "conditional_nominal_vendor_close",
        "cash_failure": "false", "basis_failure": "false", "share_factor_from_anchor": "1",
        "source_close_usd": quoted, "admissible_close_usd": quoted,
    }
    orders = [{
        "security_id": ISSUE, "held": case.held, "change": case.sent,
        "limit_cents": case.limit, "required_exit": case.required_exit,
    }] if case.sent or case.literal_zero else []
    return {
        "op": "close", "model": "H", "signal": SIGNAL, "date": day, "days": list(DAYS),
        "account": {
            "date": SIGNAL, "model": "H", "cash_micro": case.cash,
            "nav_micro": case.cash + case.held * MARK * CENT_MICRO, "stock": stock,
            "marks_cents": marks, "unsettled": [], "rights": [],
        },
        "orders": orders,
        "closes": [dict(price)] if orders or stock else [],
        "execution": [dict(price)] if orders and not case.absent_quote else [],
        "settlement": [{
            "sale_date": day, "settlement_t_plus_2": DAYS[2], "first_open_strictly_after": DAYS[3],
        }],
    }


def fixtures(bp, buy, sell):
    required = SHARES * buy * (CENT_MICRO + bp)
    common = SHARES * buy * (CENT_MICRO + max(RATES))
    enough = START_CASH >= required
    shortage = "INSUFFICIENT_SIGNAL_CASH"
    invalid_amount = "ZERO_ORDER_OR_SELL_ABOVE_HOLDING"
    return (
        Case("BUY_AT_LIMIT", SHARES, buy, buy, WELL_FUNDED, expected_filled=SHARES),
        Case("BUY_BETTER_TICK", SHARES, buy, buy - 1, WELL_FUNDED, expected_filled=SHARES),
        Case("BUY_WORSE_TICK", SHARES, buy, buy + 1, WELL_FUNDED, expected_filled=0),
        Case("SELL_AT_LIMIT", -SHARES, sell, sell, WELL_FUNDED, held=SHARES, expected_filled=-SHARES),
        Case("SELL_BETTER_TICK", -SHARES, sell, sell + 1, WELL_FUNDED, held=SHARES, expected_filled=-SHARES),
        Case("SELL_WORSE_TICK", -SHARES, sell, sell - 1, WELL_FUNDED, held=SHARES, expected_filled=0),
        Case("NO_ORDER", 0, buy, MARK, WELL_FUNDED, expected_filled=0),
        Case("LITERAL_ZERO_LEGACY_ORDER", 0, buy, MARK, WELL_FUNDED, literal_zero=True,
             expected_status="STOP", expected_reason=invalid_amount),
        Case("SELL_WITHOUT_HOLDING", -SHARES, sell, sell, WELL_FUNDED,
             expected_status="STOP", expected_reason=invalid_amount),
        Case("MISSING_EXECUTION_PRICE", SHARES, buy, MARK, WELL_FUNDED, absent_quote=True,
             expected_status="UNKNOWN", expected_reason="SOURCE_MISSING"),
        Case("RIGHT_NOT_AVAILABLE", SHARES, buy, MARK, START_CASH,
             expected_status="OK" if enough else "STOP", expected_reason="" if enough else shortage,
             expected_filled=SHARES if enough else None),
        Case("RIGHT_AVAILABLE", SHARES, buy, MARK, START_CASH + RIGHT, expected_filled=SHARES),
        Case("OWN_RESERVE_MINUS_MICRO", SHARES, buy, MARK, required - 1,
             expected_status="STOP", expected_reason=shortage),
        Case("OWN_RESERVE_EQUAL", SHARES, buy, MARK, required, expected_filled=SHARES),
        Case("OWN_RESERVE_PLUS_MICRO", SHARES, buy, MARK, required + 1, expected_filled=SHARES),
        Case("COMMON_RESERVE_MINUS_MICRO_WORSE_TICK", SHARES, buy, buy + 1, common - 1,
             expected_status="OK" if bp == 3 else "STOP", expected_reason="" if bp == 3 else shortage,
             expected_filled=0 if bp == 3 else None),
        Case("COMMON_RESERVE_EQUAL_WORSE_TICK", SHARES, buy, buy + 1, common, expected_filled=0),
        Case("REQUIRED_EXIT_AT_LIMIT", -SHARES, sell, sell, WELL_FUNDED, held=SHARES, required_exit=True,
             expected_filled=-SHARES),
        Case("REQUIRED_EXIT_WORSE_TICK", -SHARES, sell, sell - 1, WELL_FUNDED, held=SHARES, required_exit=True,
             expected_filled=0),
    )


def fill_request(bp, sent, limit, price):
    return {"op": "fill", "bp": bp, "sent": sent, "limit_cents": limit, "price_cents": price}


def compare_case(kernel, bp, case):
    request = fixture_request(case)
    before = deepcopy(request)
    result = kernel.process(request)
    if request != before:
        raise ArithmeticError(f"Изменилась искусственная исходная запись {case.label}")
    status = result["status"]
    issues = result.get("issues", [])
    reason = issues[0]["reason"] if issues else ""
    if (status, reason) != (case.expected_status, case.expected_reason):
        raise ArithmeticError(f"Закрепленная функция дала другой статус {bp}/{case.label}")
    acceptable = status == "OK"
    filled = gross = fee = release = None
    if acceptable:
        old_fills = result["fills"]
        if case.sent == 0:
            if old_fills:
                raise ArithmeticError("При отсутствии подачи возникло исполнение")
            filled = gross = fee = 0
        else:
            old, = old_fills
            if (old["security_id"], old["change"], old["price_cents"], old["required_exit"]) != (
                ISSUE, case.sent, case.price, case.required_exit
            ):
                raise ArithmeticError(f"Закрепленный вызов вернул другую заявку {case.label}")
            filled, fee, release = old["filled"], old["fee_micro"], old["release"]
            gross = CENT_MICRO * case.price * abs(filled)
        if filled != case.expected_filled:
            raise ArithmeticError(f"Не совпало точное ожидаемое количество {case.label}")
        comparison = process(fill_request(bp, case.sent, case.limit, case.price))
        if comparison != {"status": "OK", "filled": filled, "fee_micro": fee, "gross_micro": gross}:
            raise ArithmeticError(f"Расходятся условное исполнение или суммы {bp}/{case.label}")
        if release != (DAYS[3] if filled < 0 else None):
            raise ArithmeticError(f"Срок расчета расходится с искусственным календарем {case.label}")
    elif "fills" in result:
        raise ArithmeticError(f"Остановка вернула исполнения {case.label}")
    reserve = max(case.sent, 0) * case.limit * (CENT_MICRO + bp)
    stage = "BEFORE_FILL" if not acceptable else "LIMIT_REFUSAL" if case.sent and filled == 0 else "PRICE_OK"
    return {
        "scope": "SYNTHETIC_ONLY",
        "case": case.label,
        "bp": bp,
        "sent": case.sent,
        "held": case.held,
        "limit_cents": case.limit,
        "price_cents": None if case.absent_quote else case.price,
        "cash_micro": case.cash,
        "limit_reserve_micro": reserve,
        "cash_minus_reserve_micro": case.cash - reserve,
        "legacy_status": status,
        "legacy_reason": reason,
        "stage": stage,
        "fill_operation_compared": acceptable,
        "filled": filled,
        "gross_micro": gross,
        "fee_micro": fee,
        "required_exit": case.required_exit,
        "unfulfilled_exit": bool(case.required_exit and acceptable and filled == 0),
        "synthetic_release": release,
        "actual_execution": "UNKNOWN",
    }


def legacy_audit(repo, marks=()):
    repo = repo.resolve()
    legacy_source = repo / "research/hq_reviews" / SOURCE
    if (digest(repo / ASSEMBLER), digest(repo / SOURCES), digest(legacy_source)) != (
        ASSEMBLER_PIN, SOURCES_PIN, LEGACY_PIN
    ):
        raise ValueError("Исходный модуль или опись расходится с ревизией выдачи")

    all_rows = []
    provenance = {}
    with TemporaryDirectory(prefix="vkr-r73-sol4-") as temporary:
        root = Path(temporary)
        with isolated_module("r73_sol4_assembly", repo / ASSEMBLER) as assembler:
            for bp in RATES:
                tree = assembler.build(root / str(bp), bp)
                files = assembler.verify(tree, bp)
                candidate = tree / SOURCE
                checksum = digest(candidate)
                with isolated_module(f"r73_sol4_close_fee_{bp}", candidate) as kernel:
                    if kernel.FEE_BP != bp or kernel.CENT_MICRO != CENT_MICRO:
                        raise ValueError(f"Ставка или денежная единица не совпала в сборке {bp}")
                    buy, sell = kernel.limits_for_mark(MARK)
                    if (buy, sell) != (10_500, 9_500):
                        raise ValueError("Ценовые лимиты искусственной отметки расходятся с правилом")
                    all_rows.extend(compare_case(kernel, bp, case) for case in fixtures(bp, buy, sell))
                    mark_limits = {
                        str(mark): dict(zip(("BUY", "SELL"), kernel.limits_for_mark(mark), strict=True))
                        for mark in marks
                    }
                if assembler.verify(tree, bp) != files or digest(candidate) != checksum:
                    raise ValueError(f"Байты проверенной сборки изменились {bp}")
                provenance[str(bp)] = {
                    "verified_files": files, "module_path": SOURCE, "sha256": checksum,
                    "fee_bp": bp, "buy_limit_cents": buy, "sell_limit_cents": sell,
                    "price_limits_by_mark_cents": mark_limits,
                }
    if digest(legacy_source) != LEGACY_PIN:
        raise ValueError("Закрепленный исходник изменился")
    return {
        "summary": {
            "legacy_checks": len(all_rows),
            "compared_fills": sum(row["fill_operation_compared"] for row in all_rows),
            "legacy_stop_checks": sum(row["legacy_status"] == "STOP" for row in all_rows),
            "legacy_unknown_checks": sum(row["legacy_status"] == "UNKNOWN" for row in all_rows),
        },
        "provenance": provenance,
        "rows": {
            "fills.csv": all_rows,
            "mandatory_exit.csv": [row for row in all_rows if row["required_exit"]],
        },
    }
