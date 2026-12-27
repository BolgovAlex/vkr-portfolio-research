"""Проверка двух независимых описей датированных срезов из утвержденных файлов"""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as ad


def pin(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n"
    return ad.digest(text.encode("utf-8"))


def manifest(root, group):
    pins = ad.inventory()
    items = {}
    for year in ad.YEARS:
        name = (ad.R81+f"/shared/signals_{year}.json" if group == "forecast"
                else ad.R82+f"/shared/synthetic_{year}.json")
        data = json.loads(ad.checked(root, name, pins[name]))
        if group == "forecast":
            for signal, entry in data.items():
                for model, method in ad.METHODS.items():
                    items[f"{year}/{signal}/{model}"] = pin(entry[method])
        else:
            ad.check(data["year"] == year and data["label"] == "SYNTHETIC", year, "label")
            for signal, entry in data["signals"].items():
                key = f"{year}/{signal}"
                ids, marks = entry["active"], entry["marks_cents"]
                for model in ad.METHODS:
                    items[key+"/"+model] = pin(ad.teaching_document(data["template"], ids, signal, model))
                items[key+f"/marks/{len(ids)}"] = pin({k: marks[k] for k in ids})
                items[key+f"/marks/{len(marks)}"] = pin(marks)
    return "".join(f"{sha}  {key}\n" for key, sha in sorted(items.items()))


def program():
    names = ("adapter.py", "inputs.sha256", "synthetic.sha256", "forecast.sha256")
    return "".join(f"{ad.digest((HERE/name).read_bytes())}  {name}\n" for name in names)


def verify(root):
    pins = ad.inventory()
    for path, sha in pins.items():
        ad.checked(root, path, sha)
    group = root/ad.R82
    names = {line.removeprefix("/") for line in (group/"astra-paths.txt").read_text().splitlines()}
    ad.check(set(pins) == names, "astra-paths.txt", "inventory keys")
    for line in (group/"astra.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        ad.check(pins[name] == sha, name, "group SHA-256")
    for label in ("forecast", "synthetic"):
        ad.check((HERE/(label+".sha256")).read_bytes() == manifest(root, label).encode(), label, "dated pins")
    ad.check((HERE/"program.sha256").read_bytes() == program().encode(), "program", "version")


if __name__ == "__main__":
    verify(ad.ROOT)
