"""Замороженный точный поиск на следующих двух сигналах P19."""

import csv
import json
from argparse import ArgumentParser
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from .. import policy
from .. import run as p19
from ..exact_replay import run as p22

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "3968ae6bbd1e47a0a48a0e6f3eaef87d4acd9a009cb5f5484bb23ad6be8c4646"


def prepare():
    implementation = (HERE / "implementation.json").read_bytes()
    frozen = json.loads(implementation)
    assert set(frozen) == {"protocol.json", "run.py"}
    for name, digest in frozen.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    # Проверить принятые контракты P19 и P22 до временной подмены функций
    parent, accepted, original_pairs = p19.load_protocol()
    _, p22_implementation = p22.checked_inputs()
    assert parent["calendar_sha256"] == protocol["calendar_sha256"]
    assert (
        parent["market"]["positions_at_start"] == protocol["positions_at_start"] == {}
    )
    assert (
        D(parent["market"]["starting_settled_cash_usd"])
        == D(protocol["starting_settled_cash_usd"])
        == D(100000)
    )
    assert parent["branches"] == {
        tag: ["group" if method == "exact" else method for method in rules]
        for tag, rules in protocol["branches"].items()
    }
    path = p19.ROOT / "research/stages/s04/next/month_end_application.csv"
    p19.settlement.checked_bytes(path, protocol["calendar_sha256"])
    with path.open(newline="") as stream:
        calendar = list(csv.DictReader(stream))
    last_signal = max(original_pairs)
    rows = [
        row for row in calendar if date.fromisoformat(row["signal_date"]) > last_signal
    ][:2]
    assert len(rows) == 2
    pairs = {
        date.fromisoformat(row["signal_date"]): date.fromisoformat(row["trade_date"])
        for row in rows
    }
    market = protocol["market"]
    expected = {
        date.fromisoformat(market[f"{tag}_signal"]): date.fromisoformat(
            market[f"{tag}_execution"]
        )
        for tag in ("first", "second")
    }
    assert pairs == expected and list(pairs) == sorted(pairs)
    assert date.fromisoformat(market["last_mark"]) == max(pairs.values())
    assert set(protocol["seeds"]) == {str(day) for day in pairs}
    transferred = deepcopy(parent)
    transferred["market"].update(market)
    transferred["seeds"] = deepcopy(protocol["seeds"])
    return (
        protocol,
        transferred,
        accepted,
        pairs,
        p22_implementation,
        sha256(implementation).hexdigest(),
    )


def run():
    _, parent, accepted, pairs, p22_implementation, implementation = prepare()
    with (
        patch.object(p19, "load_protocol", return_value=(parent, accepted, pairs)),
        patch.object(policy, "decide", p22.decide),
    ):
        # Исправления прав не включены, неизвестные события остаются блокерами
        result = p19.run(dvn_cash=False)
    assert result["protocol_sha256"] == p19.PROTOCOL_SHA256
    assert result["status"] in ("complete", "blocked_ledger")
    return {
        **result,
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "parent_protocol_sha256": p19.PROTOCOL_SHA256,
        "p22_implementation_sha256": p22_implementation,
        "rights_mode": "original_unmodified",
        "signal_pairs": {str(k): str(v) for k, v in pairs.items()},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="Проверить только зафиксированные входы и календарь",
    )
    args = parser.parse_args()
    if args.preflight:
        assert not args.check
        _, _, _, pairs, p22_implementation, implementation = prepare()
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "pairs": {str(k): str(v) for k, v in pairs.items()},
                    "p22_implementation_sha256": p22_implementation,
                    "implementation_sha256": implementation,
                },
                ensure_ascii=False,
            )
        )
        return
    body = (
        json.dumps(
            p19.settlement.plain(run()), ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n"
    ).encode()
    path = HERE / "result.json"
    if args.check:
        assert path.read_bytes() == body
    else:
        with path.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()
