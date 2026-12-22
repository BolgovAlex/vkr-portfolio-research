"""Адресные пробы по замечанию ревью. Искусственное изменение кассы или позиции и NAV"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import transfer as hub
from research.hq_reviews.r26.results.sol_1 import decision


def cases():
    catalog = hub.intake.Catalog(hub.ROOT)
    accounts = hub.index(hub.rows(hub.S/"state.csv"),hub.BOOK)
    positions = hub.rows(hub.inputs.ARCHIVE/"prefix/holdings.csv")
    stamps = hub.index([v for v in hub.rows(hub.S/"windows.csv") if v["case"] == "archive_prefix"
                        and v["mode"] == hub.ledger.ON], ("model",))
    for model in hub.inputs.BOOKS:
        t = hub.JAN
        holdings = [row for row in positions if (row["model"],row["signal"]) == (model,t)]
        forecast = catalog.forecast(model,t)
        sid = "CUSIP.22160K105" if model == "B" else hub.inputs.FE
        for change in ("NONE","CASH","SHARE"):
            state = dict(accounts[model,t])
            extra = int(change == "CASH")
            items = [dict(r) for r in holdings]
            item, = [v for v in items if v["security_id"] == sid and int(v["held_shares"]) > 0]
            delta = extra
            if change == "SHARE":
                item["held_shares"] = str(int(item["held_shares"])+1)
                delta = hub.ledger.money(item["mark_usd"])
            state["settled_usd"] = hub.ledger.text(hub.ledger.money(state["settled_usd"])+extra)
            state["nav_usd"] = hub.ledger.text(hub.ledger.money(state["nav_usd"])+delta)
            obj = decision.prepare(state,items,inventory_complete=True,inventory_as_of_utc=t+"T23:00:00+00:00",
                                   **hub.binding.window_inputs(catalog,t))
            raw = hub.assembly.inventory_bytes(obj,hub.digest(forecast.files["forecast.json"]))
            pin = hub.digest(raw)
            if change == "NONE":
                hub.require(pin == stamps[model,]["inventory_sha256"],model,"initial pin")
            yield obj, raw, dict(model=model,signal=t,scope="SAVED" if change == "NONE" else "SYNTHETIC_ISOLATED",
                                 change=change,added_share=sid if change == "SHARE" else "",
                                 cash_change_usd=extra,settled_usd=state["settled_usd"],nav_usd=state["nav_usd"],
                                 positions=len(obj.holdings),inventory_sha256=pin)


def run(out):
    examples = list(cases())
    report = []
    for obj, raw, item in examples:
        try:
            hub.binding.bind_decision(hub.ROOT,obj,raw,item["inventory_sha256"])
        except hub.binding.Refusal as exc:
            hub.require(exc.status == "STOP" and "отличается от ожидаемого" in str(exc),item,exc)
            status = "STOP"
        else:
            status = "PASS"
        hub.require(status == ("PASS" if item["change"] == "NONE" else "STOP"),item)
        report.append(dict(**item,r28_bind=status,search="NOT_RUN"))
    hub.require(len(report)==9,"coverage")
    hub.emit(out/"january.csv",report)
    print("MATCH 3 saved January inputs, 6 archive mismatches on synthetic +1 USD or +1 share")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
