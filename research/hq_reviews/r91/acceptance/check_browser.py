"""Дополнительная автономная проверка представления в браузере с Playwright"""

import csv
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
MODELS = "HBM"
PAIRS = ("B-M", "B-H", "H-M")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def printed(v):
    return Decimal(
        "".join(v.split())
        .replace("−", "-")
        .replace(",", ".")
        .removesuffix("$")
        .removesuffix("б.п.")
        .removesuffix("%")
    )


def close(v, x):
    assert abs(printed(v) - Decimal(x)) <= Decimal("0.005001"), (v, x)


def run(browser, save):
    context = browser.new_context(offline=True)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: errors.append(r.url) if r.url.startswith(("http:", "https:")) else None)
    page.goto((HERE / "output/portfolio.html").as_uri())
    tables = HERE.parent / "results"
    daily = {
        (r["year"], r["date"], r["model"]): r["nav_usd"] for r in read(tables / "sol_2/output/daily.csv")
    }
    parts = ["astra", "sol_1", "sol_2", "sol_3", "sol_4"]
    raw = {
        role: {
            (r["year"], r["window"], r.get("model", r.get("pair"))): r
            for r in read(tables / role / "output/screen.csv")
        }
        for role in parts
    }
    for width in (1370, 768, 701, 393, 320):
        page.set_viewport_size({"width": width, "height": 920})
        assert "R91" in page.locator("header").inner_text()
        for year in ("2019", "2020", "2021"):
            page.locator("#years button", has_text=year).click()
            for w in ["YEAR", "CORE", *map(str, range(13))] if width == 1370 else ["YEAR", "0", "12"]:
                # Снимаем фактические подписи, числа и геометрию, не обращаясь к объекту данных страницы
                page.select_option("#window", w)
                snap = page.evaluate("""() => {
                const q=s=>document.querySelector(s),all=s=>[...document.querySelectorAll(s)];
                const t=s=>all(s).map(b=>b.textContent);
                const res={cards:t('.amount'),returns:t('.change'),range:q('#range').textContent};
                res.gaps={};
                for(const opt of q('#pair').options){
                  q('#pair').value=opt.value;q('#pair').dispatchEvent(new Event('change'));
                  res.gaps[opt.value]=q('#difference').textContent;
                }
                res.wide=false;
                for(const tab of all('#tabs button')){
                   tab.click();
                   res[tab.value]=all('#details tbody tr').map(row=>[...row.querySelectorAll('td')].map(c=>c.textContent));
                   if(document.documentElement.scrollWidth>window.innerWidth||q("#details").getBoundingClientRect().right>q(".detail").getBoundingClientRect().right)res.wide=true;
                }
                return res;
                }""")
                assert not snap["wide"], (width, year, w)
                for i, m in enumerate(MODELS):
                    k = year, w, m
                    book = raw["sol_2"][k]
                    assert ".".join(book["end"].split("-")[::-1]) in snap["range"]
                    close(snap["cards"][i], book["end_usd"])
                    close(
                        snap["returns"][i],
                        100 * (Decimal(book["end_usd"]) / Decimal(book["start_usd"]) - 1),
                    )
                    close(snap["risk"][i][0], book["max_drawdown_pct"])
                    for tag, role, fields in (
                        ("assets", "sol_3", "equity_usd cash_usd sales_usd rights_usd nav_usd"),
                        ("orders", "sol_4", "submitted recorded missing buy_usd sell_usd fee_usd"),
                    ):
                        for value, field in zip(
                            snap[tag][i][: len(fields.split())], fields.split(), strict=True
                        ):
                            close(value, raw[role][k][field])
                    flow = raw["sol_4"][k]
                    share, nominal = snap["orders"][i][6:]
                    if int(flow["submitted"]):
                        close(share, 100 * Decimal(flow["recorded"]) / Decimal(flow["submitted"]))
                    else:
                        assert share == "Нет подач"
                    close(nominal, (Decimal(flow["buy_usd"]) + Decimal(flow["sell_usd"])) / 1000)
                for i, p in enumerate(PAIRS):
                    k = year, w, p
                    close(snap["gaps"][p], raw["astra"][k]["diff_bp"])
                    for value, field in zip(
                        snap["hold"][i],
                        ("left_positions", "right_positions", "common", "union", "jaccard_pct"),
                        strict=True,
                    ):
                        close(value, raw["sol_1"][k][field])
                assert len(snap["growth"]) == 3
        page.locator("#mode button").last.click()
        page.locator("#plot").focus()
        page.keyboard.press("Home")
        assert (
            page.locator("#tip").is_visible()
            and page.locator("#plot").get_attribute("aria-valuenow") == "0"
        )
        page.keyboard.press("End")
        page.keyboard.press("Escape")
        assert not page.locator("#tip").is_visible()
        page.locator("[data-model=M]").click()
        assert page.locator("[data-model=M]").get_attribute("aria-pressed") == "true"
        page.locator("[data-model=M]").click()
        page.locator("#mode button").first.click()
        page.locator("summary").click()
        assert page.locator("#links a").count() == 5
        page.locator("summary").click()
    for year, w in (("2019", "YEAR"), ("2020", "CORE"), ("2021", "0"), ("2021", "12")):
        page.locator("#years button", has_text=year).click()
        page.select_option("#window", w)
        with page.expect_download() as grab:
            page.locator("#export").click()
        path = save / grab.value.suggested_filename
        grab.value.save_as(path)
        got = read(path)
        meta = raw["sol_2"][year, w, "H"]
        dates = sorted({d for y, d, _ in daily if y == year and meta["start"] <= d <= meta["end"]})
        assert [x["date"] for x in got] == dates
        for row in got:
            assert row["year"] == year and row["window"] == w
            assert all(row[m + "_USD"] == daily[year, row["date"], m] for m in MODELS)
    assert not errors, errors[:3]
    context.close()


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as d:
        browser = pw.chromium.launch(
            headless=True, executable_path=sys.argv[1] if len(sys.argv) > 1 else None
        )
        run(browser, Path(d))
        print("PASS", browser.version, "45 windows, 5 layouts, 5 tabs, 4 downloads, offline")
        browser.close()
