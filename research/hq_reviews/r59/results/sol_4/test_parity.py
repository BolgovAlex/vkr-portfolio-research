from copy import deepcopy
from decimal import Decimal
import unittest

from parity import ParityError, parity_tables


SIGNAL = "2019-12-31"
DAYS = ("2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07")


def case():
    ids = ("A", "B")
    members = [{"signal": SIGNAL, "security_id": issue} for issue in ids]
    marks = [
        {**members[0], "nominal_mark_admitted": "1", "mark_usd": "24.0", "mark_status": "admitted"},
        {**members[1], "nominal_mark_admitted": "0", "mark_usd": "",
         "mark_status": "insufficient_published_nominal_anchors"},
    ]
    closes = {
        (SIGNAL, day): [
            {**member, "date": day, "admissible": "OK", "source_close_usd": "24.3",
             "admissible_close_usd": "24.3", "source_status": "candidate", "reason": ""}
            for member in members
        ]
        for day in DAYS
    }
    closes[SIGNAL, DAYS[1]][1].update(
        admissible="UNKNOWN", admissible_close_usd="", source_status="unresolved_price_basis",
        basis_failure="true", reason="BASIS_FAILURE",
    )
    execution = {(SIGNAL, DAYS[0]): deepcopy(closes[SIGNAL, DAYS[0]])}
    execution[SIGNAL, DAYS[0]][1].update(admissible="UNKNOWN", admissible_close_usd="", reason="SOURCE_MISSING")
    settlement = {}
    for index, day in enumerate(DAYS):
        settle = DAYS[index + 2] if index + 2 < len(DAYS) else "UNKNOWN"
        release = DAYS[index + 3] if index + 3 < len(DAYS) else "UNKNOWN"
        settlement[day] = [{
            "sale_date": day, "settlement_t_plus_2": settle, "first_open_on_or_after": settle,
            "first_open_strictly_after": release, "actual_cash_available": "UNKNOWN",
        }]
    return {SIGNAL: (DAYS, ids)}, {
        "universe": {SIGNAL: members}, "marks": {SIGNAL: marks}, "closes": closes,
        "execution": execution, "settlement": settlement,
    }


def prepare(request):
    if request["op"] == "marks":
        rows = deepcopy(request["marks"])
        if request["path"] == "zero":
            for row in rows:
                if row["nominal_mark_admitted"] == "1":
                    row["mark_usd"] = f'{Decimal(row["mark_usd"]):.2f}'
        return {"status": "OK", "marks": rows}
    prices = {name: deepcopy(request[name]) for name in ("closes", "execution", "settlement")}
    if request["path"] == "zero":
        for name in ("closes", "execution"):
            for row in prices[name]:
                if row["admissible"] == "OK":
                    for field in ("admissible_close_usd", "source_close_usd"):
                        row[field] = f"{Decimal(row[field]):.2f}"
    return {"status": "OK", "prices": prices}


class ParityTests(unittest.TestCase):
    def test_isolated_preparation_preserves_fields_and_horizon(self):
        grid, sources = case()
        snapshots = []

        def observe(request):
            snapshots.append(deepcopy(request))
            return prepare(request)

        tables = parity_tables(grid, sources, observe)
        self.assertEqual(len(snapshots), 2 * (1 + len(DAYS)))
        for nominal, zero in zip(snapshots[::2], snapshots[1::2], strict=True):
            self.assertEqual(nominal["path"], "nominal")
            self.assertEqual(zero["path"], "zero")
            self.assertEqual({**nominal, "path": "zero"}, zero)
        for request in snapshots[:2]:
            self.assertEqual(set(request), {"op", "path", "signal", "date", "universe", "marks"})
            self.assertEqual(request["date"], SIGNAL)
        for request in snapshots[2:]:
            self.assertTrue(all(row["date"] == request["date"] for row in request["closes"]))
            self.assertEqual(bool(request["execution"]), request["date"] == DAYS[0])

        row, = tables["parity.csv"]
        self.assertEqual((row["marks_known"], row["marks_unknown"], row["marks_basis_unknown"]), (1, 1, 1))
        self.assertEqual((row["closes_known"], row["closes_unknown"], row["closes_basis_unknown"]), (7, 1, 1))
        self.assertEqual((row["execution_known"], row["execution_unknown"]), (1, 1))
        self.assertEqual((row["settlement_t_plus_2_known"], row["release_known"]), (2, 1))
        self.assertEqual(row["different_keys"], 0)
        self.assertEqual([r["reason"] for r in tables["settlement_gaps.csv"]], [
            "RELEASE_AFTER_CALENDAR", "T_PLUS_2_AFTER_CALENDAR", "T_PLUS_2_AFTER_CALENDAR",
        ])

    def test_unknown_price_converted_to_zero_is_conflict(self):
        def patch_price(request):
            answer = prepare(request)
            if request["op"] == "marks" and request["path"] == "zero":
                answer["marks"][1]["mark_usd"] = "0"
            return answer

        grid, sources = case()
        with self.assertRaises(ParityError) as raised:
            parity_tables(grid, sources, patch_price)
        self.assertEqual(raised.exception.status, "STOP")
        self.assertTrue(raised.exception.key.endswith("/B"))
        self.assertEqual(raised.exception.reason, "ZERO_MARKS_SOURCE_MISMATCH")

    def test_missing_grid_key_is_unknown(self):
        grid, sources = case()
        del sources["execution"][SIGNAL, DAYS[0]][1]
        with self.assertRaises(ParityError) as raised:
            parity_tables(grid, sources, prepare)
        self.assertEqual(raised.exception.status, "UNKNOWN")
        self.assertEqual(raised.exception.reason, "SOURCE_GRID_KEY_MISSING")

    def test_execution_outside_first_day_conflicts(self):
        grid, sources = case()
        sources["execution"][SIGNAL, DAYS[1]] = deepcopy(sources["closes"][SIGNAL, DAYS[1]])
        with self.assertRaisesRegex(ParityError, "OUTSIDE_SLICE"):
            parity_tables(grid, sources, prepare)

    def test_wrong_release_conflicts_with_calendar(self):
        grid, sources = case()
        sources["settlement"][DAYS[0]][0]["first_open_strictly_after"] = DAYS[2]
        with self.assertRaisesRegex(ParityError, "INVALID_FIRST_OPEN_STRICTLY_AFTER"):
            parity_tables(grid, sources, prepare)

    def test_t_plus_2_keeps_its_own_calendar(self):
        grid, sources = case()
        extra = ("2020-01-08", "2020-01-09")
        expanded_grid = {SIGNAL: (DAYS + extra, grid[SIGNAL][1])}
        for day in extra:
            sources["closes"][SIGNAL, day] = [
                {**row, "date": day} for row in sources["closes"][SIGNAL, DAYS[-1]]
            ]
        settlement = sources["settlement"][DAYS[1]][0]
        settlement.update(settlement_t_plus_2=extra[0], first_open_on_or_after=extra[0],
                          first_open_strictly_after=extra[1])
        table = parity_tables(expanded_grid, sources, prepare)
        difference, = table["settlement_calendar_differences.csv"]
        self.assertEqual(difference["sale_date"], DAYS[1])
        self.assertEqual(difference["second_trading_session_after_sale"], DAYS[3])
        self.assertEqual(difference["first_open_strictly_after"], extra[1])
        self.assertEqual(difference["first_session"], 0)

    def test_in_place_preparation_is_rejected(self):
        def mutate(request):
            answer = prepare(request)
            request["marks"].clear()
            return answer

        grid, sources = case()
        with self.assertRaisesRegex(ParityError, "REQUEST_MUTATION"):
            parity_tables(grid, sources, mutate)


if __name__ == "__main__":
    unittest.main()
