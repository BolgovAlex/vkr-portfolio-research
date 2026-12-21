"""Адресная проверка внешней описи для шести входов nominal"""
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import intake as api


def check_binding(catalog, m, t, expected):
    packet = catalog.forecast(m,t)
    own = catalog.nominal(packet)
    pins = json.loads(own.lock)["hashes"]
    api.require(api.digest(own.lock) == expected["inventory_sha256"],"changed inventory")
    files = {k:v for k,v in own.files.items() if k != "forecast.json"}
    # Та же численная отметка, другой файл и заново подсчитанный хеш
    lines = files["marks.csv"].splitlines(keepends=True)
    lines[1] = lines[1].removesuffix(b"\n")+b"0\n"
    files["marks.csv"] = b"".join(lines)
    pins["marks.csv"] = api.digest(files["marks.csv"])
    try:
        catalog.bind(packet,files,dict(model=m,signal=t,hashes=pins,complete=True))
    except api.Refusal as err:
        api.require(err.status == "STOP" and str(err) == "nominal state replaced","wrong refusal")
    else:
        raise ValueError(f"{m} {t} accepted replacement marks hash")
    actual = catalog.consume(own)
    api.require(actual["positions"] == int(expected["positions"]), "position count")
    print("PASS", m, t, "original inventory and state, STOP on replacement marks hash")


if __name__ == "__main__":
    catalog = api.Catalog(sys.argv[1])
    with (api.HERE/"output/states.csv").open(newline="",encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for day in api.SHORT:
        for model in api.METHOD:
            expected = api.unique((r for r in rows if (r["model"],r["signal"]) == (model,day)),model+day)
            check_binding(catalog,model,day,expected)
