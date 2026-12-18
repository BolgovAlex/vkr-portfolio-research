"""Автономно восстановить М05-T3 и проверить все файлы выдачи."""
from hashlib import sha1, sha256
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from build_reports import calculate, fmt, reports


PIN_CATALOG_SHA256 = "6bfb80224b8ffc30fa5cbb76e9eb5ca62c534e0f5ae6db25c12a2c5eb64e820c"
U4_MANIFEST = "sources/u4/M05_U4/inputs.json"
SVG = "{http://www.w3.org/2000/svg}"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(content):
    return sha256(content).hexdigest()


def read(root, rel):
    path = (root / rel).resolve()
    require(path.is_relative_to(root), f"Путь вне архива {rel}")
    return path.read_bytes()


def check_sources(root, raw):
    sources = json.loads(raw)
    files = set()
    seen_u4 = {}
    for item in sources:
        rel = item["archive_path"]
        require(rel.startswith("sources/") and rel not in files, f"Двойная запись источника {rel}")
        content = read(root, rel)
        require(digest(content) == item["sha256"], f"SHA-256 входа {rel}")
        blob = sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
        require(blob == item["blob"], f"Git blob входа {rel}")
        files.add(rel)
        if item["u4_input"]:
            key = item["revision"], item["path"]
            binding = item["sha256"], item["blob"]
            require(seen_u4.setdefault(key, binding) == binding, f"Конфликт привязок U4 {key}")
    actual = {p.relative_to(root).as_posix() for p in (root / "sources").rglob("*") if p.is_file()}
    require(actual == files, "Состав исходных файлов")
    expected = json.loads(read(root, U4_MANIFEST))
    pins = {(row["revision"], row["path"]): (row["sha256"], row["blob"]) for row in expected}
    require(len(expected) == len(pins) == 42 and seen_u4 == pins, "Полнота 42 входов U4")
    return len(files)


def check_figure(raw, data):
    svg = ET.fromstring(raw)
    require(svg.tag == SVG + "svg", "Формат рисунка")
    nodes = {element.attrib["id"]: element for element in svg.iter() if "id" in element.attrib}
    for key, label in data["numeric_labels"].items():
        require(key in nodes, f"Пропущена подпись рисунка {key}")
        labels = ["".join(el.itertext()) for el in nodes[key].iter(SVG + "text")]
        require(labels == [label], f"Число на рисунке {key}")
    require(
        all(element.tag not in (SVG + "script", SVG + "image")
            and all(name.split("}")[-1] != "href" or value.startswith("#")
                    for name, value in element.attrib.items())
            for element in svg.iter()),
        "Внешний ресурс рисунка",
    )


def main(root=ROOT):
    require(not sys.flags.optimize, "Режим Python без -O")
    catalog = read(root, "release_pins.json")
    require(digest(catalog) == PIN_CATALOG_SHA256, "Хеш перечня артефактов")
    artifacts = json.loads(catalog)
    contents = {}
    for path, want in artifacts.items():
        raw = read(root, path)
        require(digest(raw) == want, f"SHA-256 артефакта {path}")
        contents[path] = raw
    n_sources = check_sources(root, contents["sources.json"])
    state = calculate(root)
    outputs = reports(state)
    for path, expected in outputs.items():
        require(read(root, path) == expected, f"Регенерация {path}")
    check_figure(contents["figure.svg"], json.loads(outputs["figure_data.json"]))
    money = state["money"]["summary"]
    paired = state["paired"]
    print(f"Входы U4 42, файлов источников {n_sources}")
    print(f"Ключи {money['keys']}, разные трассы {money['distinct_trace_sha256']}, "
          f"PASS {money['counts']['PASS']}, FAIL {money['counts']['FAIL']}, UNKNOWN {money['counts']['UNKNOWN']}")
    print("Максимальная потеря", fmt(money["max_loss_usd"]), "USD")
    print("Разность VaR99", fmt(paired["full"]["minimum"]["difference"], signed=True),
          fmt(paired["full"]["maximum"]["difference"], signed=True), "USD")
    print("Девять остатков и D", fmt(paired["nine"]["minimum"]["difference"], signed=True), "USD")
    print(f"Участков q {len(paired['full']['pieces'])}, законов {len(state['money']['laws'])}, "
          f"новых вызовов движка {state['new_engine_calls']}")
    print("Глава, таблицы и рисунок сверены")


if __name__ == "__main__":
    main()
