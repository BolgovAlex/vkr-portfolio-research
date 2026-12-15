"""Перепривязка трех заданных сценарных книг по неизмененному trace."""

import argparse
import gzip
import json
import os
from datetime import date
from fractions import Fraction
from hashlib import file_digest, sha256
from pathlib import Path
from unittest.mock import patch

ORIGIN = "2018-04-30"
FINAL = "2019-05-01"
PROFILE = "conservative"
CAP = 20
MODE = 0
AREA = Path("research/algorithm_growth/annual_joint_caps")
EARLY_FILE = Path("research/algorithm_growth/round10/m05/replay.py")
CASES = (
    ("kelly", "pair_24"),
    ("kelly", "pair_34"),
    ("markowitz", "pair_24"),
)
TRANSFER = "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73"
PROTOCOL = "38b541503489114ca6acae082e88082d6b9e856803dce0a9b45e277df6ba2e52"
ANNUAL = "987c9904c1a0ccf09074bd05372ebe878e43c97b27fe6bbebcd182af2edf55b7"
EARLY_PROTOCOL = "deaccea445d8a1bff8271ea74310d20ae10ba4de1892f58589c34cd26a7253c8"
SOURCE = {
    "SPY": "907c321eccb99865784779d3776e6e69718456b877464d7933b1c858a5bf2f01",
    "ledger_gate": "fab41fedf2106b30d49992c5786a907cee016f8ab0e30e121d772a2afdb8a198",
    "development": "1039b4695969eaddb4d74ee092fa0c8c230a8eda61f80ef9996528d9b31c6af7",
    "nominal_year": "b2763fea99b3329e6d310674dd2457b0347a6bebe295692fa257adabc4eb4015",
}
LAYERS = {
    "Round8": "2f3a67e39407c96b495262d67b393f4dc51c88c6e10bff6ceb902ad4aab0ae7e",
    "Round9": "53ef3da461d622b2387223e6e80f74cdc700fb07d06e7def076ccbc9e034e3db",
    "year_end": "42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab",
}
RAW_INPUTS = {
    "data/release_v1/prices/raw/events_BHF.json": "0bee025340190f117515554563bdccc9f88e3c500f8f051f49aad4982f139275",
    "data/release_v1/prices/raw/events_MET.json": "237b448ab3585c2a045f3a1d771a0530073e6d294da77a2c09240221dcf03fed",
    "data/release_v1/prices/raw/nasdaq_div_AVGO.json": "07e1a743c858997a457d9e644ef9afd516c6bf35f10207f768eb136c15b22e85",
}
NAV_PARTS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)


class CheckError(ValueError):
    """Идентичность входов или трассы не подтверждена."""


def require(condition, message):
    if not condition:
        raise CheckError(message)


def digest_file(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def assert_file(path, expected):
    require(Path(path).is_file(), f"Нет файла {path}, ожидается SHA-256 {expected}")
    actual = digest_file(path)
    require(actual == expected, f"{path}: SHA-256 {actual}, ожидается {expected}")


def trace_bytes(trace):
    return json.dumps(
        trace, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def output_json(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, sort_keys=True, indent=2, allow_nan=False)
        file.write("\n")


def output_trace(path, raw):
    with path.open("xb") as file:
        file.write(raw)
    return digest_file(path)


def published(base):
    path = base / AREA / "transfer/paths.json.gz"
    assert_file(path, TRANSFER)
    with gzip.open(path, "rt", encoding="utf-8") as file:
        modes = json.load(file)[ORIGIN]
    archive = next(value for value in modes if value["mode"] == MODE)
    require(
        archive["source_sha256"] == SOURCE and archive["protocol_sha256"] == PROTOCOL,
        "Происхождение принятой сводки",
    )
    return archive


def verify_sources(base, engine, early, overlay, core, wide):
    files = {
        "annual": (Path(core.__file__), base / AREA / "replay.py", ANNUAL),
        "nominal_year": (
            Path(wide.__file__),
            early / EARLY_FILE,
            SOURCE["nominal_year"],
        ),
        "ledger_gate": (
            Path(core.GATE.__file__),
            engine / "tools/s09/wide_2020_risk_gate.py",
            SOURCE["ledger_gate"],
        ),
        "development": (
            Path(core.DEVELOPMENT.__file__),
            engine / "tools/s09/m03_wide_development.py",
            SOURCE["development"],
        ),
        "Round8": (
            Path(core.paired.historic.__file__),
            overlay / "research/algorithm_growth/round8/m05/replay.py",
            LAYERS["Round8"],
        ),
        "Round9": (
            Path(core.paired.__file__),
            overlay / "research/algorithm_growth/round9/m05/replay.py",
            LAYERS["Round9"],
        ),
        "year_end": (
            Path(core.year.__file__),
            overlay / "research/algorithm_growth/round10/m05/year_end_2021/run.py",
            LAYERS["year_end"],
        ),
    }
    for label, (actual, expected_path, expected_sha) in files.items():
        require(
            actual.resolve() == expected_path.resolve(),
            f"Физический импорт {label}: {actual}",
        )
        assert_file(actual, expected_sha)
    assert_file(wide.PROTOCOL, EARLY_PROTOCOL)
    assert_file(engine / core.price_model.load_plan()["benchmark"], SOURCE["SPY"])
    for path, digest in RAW_INPUTS.items():
        assert_file(engine / path, digest)
    return {
        label: {"path": str(path.resolve()), "sha256": expected}
        for label, (path, _, expected) in files.items()
    }


def check_packed(core, packed, expected):
    trace = packed["trace"]
    body = trace_bytes(trace)
    actual = sha256(body).hexdigest()
    require(
        actual == core.digest(trace) == expected,
        f"SHA trace {actual}, ожидается {expected}",
    )
    return body


def self_test(core, scratch):
    """Штатная упаковка синтетического счета и тот же способ записи."""
    from decimal import Decimal

    day = date.fromisoformat(FINAL)
    account = (
        (
            {"last_completed_session": FINAL, "unknown": None, "refusals": {}},
            [],
            [],
            [],
        ),
        {"maximum_nav_error_usd": "0"},
        [
            {
                "date": day,
                "nav_usd": Decimal(100000),
                "drawdown": Decimal(0),
                "settled_cash_usd": Decimal(99000),
                "unsettled_sales_usd": Decimal(0),
                "dividend_receivables_usd": Decimal(10),
                "marked_positions_usd": Decimal(990),
                "receivable_count": 1,
            }
        ],
        {},
    )
    args = account, [FINAL], Decimal(100000)
    unmodified = core.paired.pack(*args)
    digest = core.digest(unmodified["trace"])
    second = core.paired.pack(*args)
    raw = check_packed(core, second, digest)
    require(
        output_trace(scratch / "synthetic-trace.json", raw) == digest,
        "Подмена при записи",
    )
    require(
        second == unmodified and core.digest(second["trace"]) == digest,
        "Упаковка изменила исходную трассу",
    )
    output_json(scratch / "synthetic.json", {"trace_sha256": digest, "status": "PASS"})


def summarize_bound(packed, expected):
    daily = packed["trace"]["daily_common"]
    journal = packed["trace"]["accounting_full_own_trace"]
    last = daily[-1]
    parts = {field: Fraction(last[field]) for field in NAV_PARTS}
    nav = Fraction(last["nav_usd"])
    fee = Fraction(journal["fees_usd"])
    require(
        packed["complete"] is True
        and packed["last_mark"] == FINAL
        and len(daily) == 253,
        "Неполная книга на 01.05.2019",
    )
    require(
        sum(parts.values()) == nav == Fraction(expected["nav_usd"])
        and parts["marked_positions_usd"] == Fraction(expected["retained_equity_usd"])
        and fee == Fraction(expected["fees_usd"])
        and parts["dividend_receivables_usd"]
        == Fraction(journal["ending_receivables_usd"])
        and parts["unsettled_sales_usd"]
        == Fraction(journal["ending_unsettled_sales_usd"]),
        "Итоговые суммы расходятся с архивом или проводками",
    )
    rights = parts["dividend_receivables_usd"]
    paid = Fraction(journal["gross_distributions_usd"])
    loss = 100000 - nav + Fraction(26, 125) * parts["marked_positions_usd"]
    stress = loss + rights
    return {
        "terminal": FINAL,
        "trace_sha256": expected["trace_sha256"],
        "nav_usd": str(nav),
        **{field: str(value) for field, value in parts.items()},
        "open_claims": last["receivable_count"],
        "fees_usd": str(fee),
        "turnover_usd": str(Fraction(journal["traded_notional_usd"])),
        "paid_claims": journal["released_dividend_claims"],
        "paid_dividends_usd": str(paid),
        "loss_before_writeoff_usd": str(loss),
        "slack_usd": str(10000 - loss),
        "loss_after_writeoff_usd": str(stress),
        "passes_terminal_stress": stress <= 10000,
    }


def run_group(core, wide, archive, transfer, out, group, state):
    from ledger_witness import build_witness

    methods = {method for method, _ in group}
    require(len(methods) == 1, "Одна политика на проход")
    method = group[0][0]
    masks = tuple(mask for _, mask in group)
    plans = core.study_spec
    source_inputs = core.native_inputs
    ledger_case = core.GATE.ledger_case
    pack_case = core.paired.pack
    source_rights = []
    current = []
    processed = []
    reported = archive["results"][f"{PROFILE}/{method}/{CAP}"]

    def restricted_plan(path, origin):
        require(path == transfer and origin == ORIGIN, "Другой календарь")
        plan, digest = plans(path, origin)
        require(digest == PROTOCOL and plan["terminal"] == FINAL, "Другой протокол")
        return {
            **plan,
            "profiles": {PROFILE: plan["profiles"][PROFILE]},
            "methods": [method],
            "ceiling_percent": [CAP],
            "access": {mask: plan["access"][mask] for mask in masks},
        }, digest

    def remember_rights(origin, terminal, rule):
        require((str(origin), str(terminal)) == (ORIGIN, FINAL), "Даты ленты")
        prepared = source_inputs(origin, terminal, rule)
        require(
            not source_rights and prepared[3] is wide,
            "Лента не закреплена за ранним слоем",
        )
        source_rights.append(prepared[2])
        return prepared

    def one_allowed_book(book_method, inputs, *args):
        require(
            book_method == method and len(processed) < len(masks) and not current,
            "Попытка расчета вне трех закрепленных книг",
        )
        clocks = tuple(inputs[3])
        require(
            len(clocks) == 253 and (str(clocks[0]), str(clocks[-1])) == (ORIGIN, FINAL),
            "Границы книги",
        )
        name = f"{method}-{masks[len(processed)]}"
        state["ledger_calls"].append(name)
        state["pending"] = name
        print("ledger_case", name, flush=True)
        account = ledger_case(book_method, inputs, *args)
        current.append((name, inputs, account))
        return account

    def capture(account, chronology, initial):
        require(len(current) == 1 and current[0][2] is account, "Пакет другой книги")
        name, inputs, _ = current.pop()
        expected = reported[masks[len(processed)]]
        packed = pack_case(account, chronology, initial)
        body = check_packed(core, packed, expected["trace_sha256"])
        require(
            output_trace(out / f"{name}.trace.json", body) == expected["trace_sha256"],
            "SHA записи trace",
        )
        witness = build_witness(inputs, source_rights[0], packed["trace"])
        require(
            core.digest(packed["trace"]) == expected["trace_sha256"],
            "Выгрузка изменила trace",
        )
        witness["trace_sha256"] = expected["trace_sha256"]
        output_json(out / f"{name}.witness.json", witness)
        output_json(out / f"{name}.json", summarize_bound(packed, expected))
        processed.append(name)
        state["verified"].append(name)
        state["pending"] = None
        print("verified_trace", name, expected["trace_sha256"], flush=True)
        return packed

    report_path = out / f"{method}.native-report.json"
    with (
        patch.object(core, "study_spec", restricted_plan),
        patch.object(core, "native_inputs", remember_rights),
        patch.object(core.GATE, "ledger_case", one_allowed_book),
        patch.object(core.paired, "pack", capture),
    ):
        core.run(MODE, report_path, transfer_path=transfer, origin_override=ORIGIN)
    require(
        processed == [f"{method}-{mask}" for mask in masks] and not current,
        "Число точечных книг",
    )
    report = json.loads(report_path.read_bytes())
    for key in (
        "market",
        "scheduled_exec",
        "initial_trade_keys",
        "common_issue_count",
        "common_issue_ids_sha256",
        "source_sha256",
    ):
        require(report[key] == archive[key], f"Архивная метаинформация {key}")
    require(
        report["masks"] == {mask: archive["masks"][mask] for mask in masks},
        "Архивные маски",
    )
    require(
        report["results"]
        == {f"{PROFILE}/{method}/{CAP}": {mask: reported[mask] for mask in masks}},
        "Архивные итоги",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "engine", "early", "overlay", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    require(
        not any((path / ".git").exists() for path in (out, *out.parents)),
        "Результат должен лежать вне Git",
    )
    require(
        Path.cwd().resolve() == args.engine.resolve(), "Команда запускается из ENGINE"
    )
    out.mkdir(mode=0o700)
    state = {"ledger_calls": [], "verified": [], "pending": None}
    try:
        import replay as core
        from research.algorithm_growth.round10.m05 import replay as wide

        archive = published(args.base)
        imports = verify_sources(
            args.base, args.engine, args.early, args.overlay, core, wide
        )
        output_json(
            out / "inputs.json",
            {"imports": imports, "source": SOURCE, "protocol_sha256": PROTOCOL},
        )
        self_test(core, out)
        if not args.self_test:
            transfer = args.base / AREA / "transfer/protocol.json"
            run_group(core, wide, archive, transfer, out, CASES[:2], state)
            run_group(core, wide, archive, transfer, out, CASES[2:], state)
        state["status"] = "SYNTHETIC_PASS" if args.self_test else "VERIFIED"
    except Exception as error:
        state.update(
            status="BLOCKED", error_type=type(error).__name__, detail=str(error)
        )
        output_json(out / "run-status.json", state)
        raise
    output_json(out / "run-status.json", state)


if __name__ == "__main__":
    main()
