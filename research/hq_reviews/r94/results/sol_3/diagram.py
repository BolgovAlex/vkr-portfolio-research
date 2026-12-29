"""Два масштаба одного квадрата общих долей для главы ВКР."""

from fractions import Fraction
import json
from xml.etree import ElementTree as ET


def _points(line):
    return [tuple(map(Fraction, coords)) for coords in json.loads(line)]


def _polygon(points):
    def sweep(ordered):
        chain = []
        for p in ordered:
            while len(chain) > 1:
                a, b = chain[-2:]
                cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
                if cross > 0:
                    break
                chain.pop()
            chain.append(p)
        return chain[:-1]
    ordered = sorted(points)
    return sweep(ordered) + sweep(reversed(ordered))


def draw(example):
    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 880 372", role="img",
                     attrib={"aria-labelledby": "title"})
    ET.SubElement(svg, "title", id="title").text = "Границы лидерства на CORE 2020"
    ET.SubElement(svg, "rect", x="0", y="0", width="880", height="372", fill="#ffffff")
    defs = ET.SubElement(svg, "defs")

    def label(x, y, text, size=13, anchor="start"):
        ET.SubElement(svg, "text", x=str(x), y=str(y), fill="#1e3341",
                      attrib={"font-family": "system-ui, sans-serif", "font-size": str(size),
                              "text-anchor": anchor}).text = text

    leaders = {r["leader_set"]: _polygon(_points(r["closed_vertices"])) for r in example["leader_witnesses"]
               if r["dimension"] == 2 and "=" not in r["leader_set"]}
    boundaries = {r["pair"]: _points(r["equality_vertices"]) for r in example["thresholds"]}
    colors = {"H": "#dcebfa", "B": "#fce9c7", "M": "#daeede"}
    panels = ((68, Fraction(0), Fraction(1), (0, Fraction(1, 2), 1), "Единичный квадрат"),
              (499, Fraction(925, 1000), Fraction(97, 100),
               tuple(Fraction(v, 1000) for v in (925, 940, 955, 970)), "Увеличение у порогов"))
    width, height, top = 322, 190, 75
    label(440, 26, "Учет требований и лидер по росту на CORE 2020", 19, "middle")
    for n, (left, lo, hi, ticks, title) in enumerate(panels):
        clip = ET.SubElement(defs, "clipPath", id=f"axes{n}")
        ET.SubElement(clip, "rect", x=str(left), y=str(top), width=str(width), height=str(height))
        label(left + width / 2, 55, title, 14, "middle")
        clipped = ET.SubElement(svg, "g", attrib={"clip-path": f"url(#axes{n})"})

        def project(s, r):
            return left + width * (s - lo) / (hi - lo), top + height * (1 - r)

        def xy(p):
            x, y = project(*p)
            return f"{float(x):.4f},{float(y):.4f}"

        for name, points in leaders.items():
            ET.SubElement(clipped, "polygon", points=" ".join(map(xy, points)), fill=colors[name])
        for pair, color in (("B-H", "#225886"), ("B-M", "#974a23")):
            points = boundaries[pair]
            if len(points) == 2:
                extra = {"stroke-dasharray": "6 5"} if pair == "B-M" else {}
                ET.SubElement(clipped, "polyline", points=" ".join(map(xy, points)), fill="none", stroke=color,
                              attrib={"stroke-width": "2", **extra})
        ET.SubElement(svg, "rect", x=str(left), y=str(top), width=str(width), height=str(height),
                      fill="none", stroke="#627584")
        for r in (0, Fraction(1, 2), 1):
            _, y = project(lo, r)
            label(left - 9, float(y) + 4, str(float(r)).replace(".", ",").removesuffix(",0"), anchor="end")
        for s in ticks:
            x, _ = project(s, 0)
            label(float(x), top + height + 21, str(float(s)).replace(".", ",").removesuffix(",0"), anchor="middle")
        label(left + width / 2, top + height + 45, "Доля выручки к расчету, s", anchor="middle")

    label(440, 342, "Доля прав r идет от 0 внизу до 1 вверху", anchor="middle")
    label(440, 363, "Голубая область - лидер H, бежевая - B. Сплошная линия B=H, пунктир B=M",
          anchor="middle")
    return ET.tostring(svg, encoding="unicode") + "\n"
