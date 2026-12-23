#!/usr/bin/env python3
"""Draws a template's thumbnail, thumbnail.jpg: its page in white, the template's frame
centered on it as the app places it, and each element's shapes in the element's color,
holes first, the outline on top. Optional holes off by default aren't drawn.

  python3 scripts/thumbnail.py templates/<id> thumbnail.jpg

The Release workflow draws it (template_index.py build) and publishes it with the template:
a thumbnail.jpg in a template's folder is never used, so no image is ever supplied by hand.

The SVG is read as the app reads a template's outlines: paths (every command), circles,
ellipses, rectangles (rounded too), lines, polylines and polygons, with their transforms,
the viewBox and the units of width and height (px at 96 per inch). Text, images, fills and
styles are ignored, and so are shapes outside the elements' groups.

Needs Pillow (requirements-dev.txt); everything else is the standard library.
"""

import io
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

NS = "{http://www.w3.org/2000/svg}"
# The thumbnail's width in px; its height follows the page's proportions.
WIDTH = 512
# Drawn this many times larger, then scaled down, for smooth lines.
SUPERSAMPLE = 4
# Line width in px: the canvas's 0.25 mm would be under half a pixel at this size.
LINE_PX = 1.5
QUALITY = 90
PAGE_COLOR = "#ffffff"
EDGE_COLOR = "#d0d0d0"
# An element's color when template.json gives none, as in the app.
DEFAULT_COLORS = {"outline": "#ff00ff", "holes": "#ff8c00"}
# Straight pieces per curve, and per full turn of an arc or a circle.
CURVE_PIECES = 16
TURN_PIECES = 64
# Page sizes in mm, portrait; landscape swaps them, as in the app.
PAGES = {
    "A5": (148.0, 210.0),
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "A2": (420.0, 594.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
    "Tabloid": (279.4, 431.8),
}
# The custom page sizes the app accepts, in mm.
MIN_PAGE_MM, MAX_PAGE_MM = 20, 1500
# Millimeters per unit of an SVG length; no unit is px.
UNITS_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96, "": 25.4 / 96}
# A number of SVG's syntax. Each part matches one way, so it can't backtrack badly, whatever
# Sonar's rule says of its shape.
NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")  # NOSONAR
UNIT_LETTERS = "abcdefghijklmnopqrstuvwxyz%"
TRANSFORM_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")
# Elements whose content is never drawn as such.
SKIPPED = {"defs", "clipPath", "mask", "symbol", "pattern", "marker", "title", "desc", "metadata", "text", "image"}

Matrix = tuple[float, float, float, float, float, float]
Point = tuple[float, float]
Polyline = tuple[list[Point], bool]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


class Error(Exception):
    pass


def multiply(m: Matrix, n: Matrix) -> Matrix:
    """m then n applied first: the matrix of m * n."""
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (a * p + c * q, b * p + d * q, a * r + c * s, b * r + d * s, a * t + c * u + e, b * t + d * u + f)


def apply(m: Matrix, point: Point) -> Point:
    a, b, c, d, e, f = m
    x, y = point
    return (a * x + c * y + e, b * x + d * y + f)


def _rotate(v: list[float]) -> Matrix:
    a = math.radians(v[0])
    cos, sin = math.cos(a), math.sin(a)
    m: Matrix = (cos, sin, -sin, cos, 0, 0)
    if len(v) == 3:
        m = multiply(multiply((1, 0, 0, 1, v[1], v[2]), m), (1, 0, 0, 1, -v[1], -v[2]))
    return m


# Each transform operation's matrix, from its arguments, and how many it takes.
TRANSFORMS = {
    "matrix": ((6,), lambda v: (v[0], v[1], v[2], v[3], v[4], v[5])),
    "translate": ((1, 2), lambda v: (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)),
    "scale": ((1, 2), lambda v: (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)),
    "rotate": ((1, 3), _rotate),
    "skewX": ((1,), lambda v: (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)),
    "skewY": ((1,), lambda v: (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)),
}


def parse_transform(text: str | None) -> Matrix:
    """The matrix of an SVG transform attribute, its operations applied right to left."""
    m = IDENTITY
    for name, args in TRANSFORM_RE.findall(text or ""):
        counts, build = TRANSFORMS[name]
        v = [float(n) for n in NUMBER_RE.findall(args)]
        if len(v) not in counts:
            raise Error(f"can't read the transform {name}({args})")
        m = multiply(m, build(v))
    return m


def length_mm(text: str | None) -> float | None:
    """An SVG length in mm, None when absent or relative (%, em)."""
    if text is None:
        return None
    text = text.strip()
    number = text.rstrip(UNIT_LETTERS)
    unit = text[len(number) :]
    number = number.strip()
    if unit not in UNITS_MM or not NUMBER_RE.fullmatch(number):
        return None
    return float(number) * UNITS_MM[unit]


def frame(svg: ET.Element) -> tuple[Matrix, float, float]:
    """The matrix from the SVG's user units to mm, and its frame's width and height in mm."""
    width, height = length_mm(svg.get("width")), length_mm(svg.get("height"))
    box = [float(n) for n in NUMBER_RE.findall(svg.get("viewBox") or "")]
    if len(box) == 4 and box[2] > 0 and box[3] > 0:
        x, y, w, h = box
        width = width if width else w * UNITS_MM["px"]
        height = height if height else h * UNITS_MM["px"]
        sx, sy = width / w, height / h
        return (sx, 0, 0, sy, -x * sx, -y * sy), width, height
    if not width or not height:
        raise Error("template.svg needs a viewBox, or a width and a height")
    px = UNITS_MM["px"]
    return (px, 0, 0, px, 0, 0), width, height


class _Scanner:
    """Reads the commands, numbers and flags of a path's d attribute."""

    def __init__(self, text: str):
        self.text = text
        self.pos = 0

    def _skip(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \t\r\n,":
            self.pos += 1

    def at_end(self) -> bool:
        self._skip()
        return self.pos >= len(self.text)

    def has_number(self) -> bool:
        return not self.at_end() and not self.text[self.pos].isalpha()

    def command(self) -> str:
        self._skip()
        c = self.text[self.pos]
        if c not in "MmZzLlHhVvCcSsQqTtAa":
            raise Error(f"path {self.text[:30]!r}: no command at {self.pos}")
        self.pos += 1
        return c

    def number(self) -> float:
        self._skip()
        found = NUMBER_RE.match(self.text, self.pos)
        if not found:
            raise Error(f"path {self.text[:30]!r}: a number is missing at {self.pos}")
        self.pos = found.end()
        return float(found[0])

    def flag(self) -> bool:
        """An arc's flag: a single 0 or 1, which may touch the next number ("a1 1 0 011 1")."""
        self._skip()
        c = self.text[self.pos : self.pos + 1]
        if c not in ("0", "1"):
            raise Error(f"path {self.text[:30]!r}: an arc flag is missing at {self.pos}")
        self.pos += 1
        return c == "1"


def _cubic(p0: Point, p1: Point, p2: Point, p3: Point) -> list[Point]:
    out = []
    for i in range(1, CURVE_PIECES + 1):
        t = i / CURVE_PIECES
        s = 1 - t
        out.append(
            (
                s**3 * p0[0] + 3 * s * s * t * p1[0] + 3 * s * t * t * p2[0] + t**3 * p3[0],
                s**3 * p0[1] + 3 * s * s * t * p1[1] + 3 * s * t * t * p2[1] + t**3 * p3[1],
            )
        )
    return out


def _quadratic(p0: Point, p1: Point, p2: Point) -> list[Point]:
    out = []
    for i in range(1, CURVE_PIECES + 1):
        t = i / CURVE_PIECES
        s = 1 - t
        out.append(
            (s * s * p0[0] + 2 * s * t * p1[0] + t * t * p2[0], s * s * p0[1] + 2 * s * t * p1[1] + t * t * p2[1])
        )
    return out


def _arc(p0: Point, rx: float, ry: float, rotation: float, large: bool, sweep: bool, p1: Point) -> list[Point]:
    """The points of an elliptical arc from p0 to p1, as SVG defines it (its implementation
    notes: from endpoints to center)."""
    if p0 == p1:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [p1]
    phi = math.radians(rotation)
    cos, sin = math.cos(phi), math.sin(phi)
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x1, y1 = cos * dx + sin * dy, -sin * dx + cos * dy
    grow = (x1 * x1) / (rx * rx) + (y1 * y1) / (ry * ry)
    if grow > 1:
        rx, ry = rx * math.sqrt(grow), ry * math.sqrt(grow)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    k = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        k = -k
    cx1, cy1 = k * rx * y1 / ry, -k * ry * x1 / rx
    cx = cos * cx1 - sin * cy1 + (p0[0] + p1[0]) / 2
    cy = sin * cx1 + cos * cy1 + (p0[1] + p1[1]) / 2

    def angle(ux: float, uy: float, vx: float, vy: float) -> float:
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)

    start = angle(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    delta = angle((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    pieces = max(2, math.ceil(abs(delta) / (2 * math.pi) * TURN_PIECES))
    out = []
    for i in range(1, pieces + 1):
        a = start + delta * i / pieces
        ex, ey = rx * math.cos(a), ry * math.sin(a)
        out.append((cos * ex - sin * ey + cx, sin * ex + cos * ey + cy))
    out[-1] = p1
    return out


class _Path:
    """What reading a path's d attribute keeps: the current point, the subpath being drawn and
    those done, and the last curve's control point (for S and T, which reflect it)."""

    def __init__(self, scanner: _Scanner):
        self.scanner = scanner
        self.x = self.y = self.start_x = self.start_y = 0.0
        self.current: list[Point] = []
        self.out: list[Polyline] = []
        self.control: Point | None = None
        self.last = ""

    def flush(self, closed: bool) -> None:
        if len(self.current) >= 2:
            self.out.append((list(self.current), closed))

    def point(self, ox: float, oy: float) -> Point:
        return (self.scanner.number() + ox, self.scanner.number() + oy)

    def reflected(self, after: str) -> Point:
        """The current point's reflection of the last control point, when the last command
        was one of after, else the current point."""
        if self.control and self.last in after:
            return (2 * self.x - self.control[0], 2 * self.y - self.control[1])
        return (self.x, self.y)

    def line_to(self, end: Point) -> None:
        self.x, self.y = end
        self.current.append(end)
        self.control = None

    def move(self, ox: float, oy: float) -> None:
        self.flush(False)
        self.x, self.y = self.point(ox, oy)
        self.start_x, self.start_y = self.x, self.y
        self.current = [(self.x, self.y)]
        self.control = None

    def line(self, ox: float, oy: float) -> None:
        self.line_to(self.point(ox, oy))

    def horizontal(self, ox: float, oy: float) -> None:
        self.line_to((self.scanner.number() + ox, self.y))

    def vertical(self, ox: float, oy: float) -> None:
        self.line_to((self.x, self.scanner.number() + oy))

    def cubic(self, ox: float, oy: float, smooth: bool = False) -> None:
        p1 = self.reflected("CS") if smooth else self.point(ox, oy)
        p2, end = self.point(ox, oy), self.point(ox, oy)
        self.current += _cubic((self.x, self.y), p1, p2, end)
        self.control = p2
        self.x, self.y = end

    def quadratic(self, ox: float, oy: float, smooth: bool = False) -> None:
        p1 = self.reflected("QT") if smooth else self.point(ox, oy)
        end = self.point(ox, oy)
        self.current += _quadratic((self.x, self.y), p1, end)
        self.control = p1
        self.x, self.y = end

    def arc(self, ox: float, oy: float) -> None:
        s = self.scanner
        rx, ry, rotation = s.number(), s.number(), s.number()
        large, sweep = s.flag(), s.flag()
        end = self.point(ox, oy)
        self.current += _arc((self.x, self.y), rx, ry, rotation, large, sweep, end)
        self.x, self.y = end
        self.control = None

    def close(self, ox: float, oy: float) -> None:
        self.flush(True)
        self.x, self.y = self.start_x, self.start_y
        self.current = [(self.x, self.y)]
        self.control = None


# What each command does; after M, more pairs of numbers are L's.
_COMMANDS = {
    "M": _Path.move,
    "L": _Path.line,
    "H": _Path.horizontal,
    "V": _Path.vertical,
    "C": _Path.cubic,
    "S": lambda p, ox, oy: p.cubic(ox, oy, smooth=True),
    "Q": _Path.quadratic,
    "T": lambda p, ox, oy: p.quadratic(ox, oy, smooth=True),
    "A": _Path.arc,
    "Z": _Path.close,
}


def path_polylines(d: str) -> list[Polyline]:
    """The subpaths of a path's d attribute, curves and arcs made of straight pieces."""
    scanner = _Scanner(d)
    path = _Path(scanner)
    while not scanner.at_end():
        c = scanner.command()
        kind = c.upper()
        while True:
            ox, oy = (path.x, path.y) if c.islower() else (0.0, 0.0)
            _COMMANDS[kind](path, ox, oy)
            path.last = kind
            if kind == "Z" or not scanner.has_number():
                break
            if kind == "M":
                kind = "L"
    path.flush(False)
    return path.out


def _ellipse(cx: float, cy: float, rx: float, ry: float) -> list[Polyline]:
    if rx <= 0 or ry <= 0:
        return []
    points = [
        (cx + rx * math.cos(2 * math.pi * i / TURN_PIECES), cy + ry * math.sin(2 * math.pi * i / TURN_PIECES))
        for i in range(TURN_PIECES)
    ]
    return [(points, True)]


def _rect(el: ET.Element) -> list[Polyline]:
    x, y = float(el.get("x", 0)), float(el.get("y", 0))
    w, h = float(el.get("width", 0)), float(el.get("height", 0))
    if w <= 0 or h <= 0:
        return []
    rx_attr, ry_attr = el.get("rx"), el.get("ry")
    rx = float(rx_attr if rx_attr is not None else ry_attr or 0)
    ry = float(ry_attr if ry_attr is not None else rx_attr or 0)
    rx, ry = min(rx, w / 2), min(ry, h / 2)
    if rx <= 0 or ry <= 0:
        return [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
    points: list[Point] = []
    quarter = TURN_PIECES // 4
    # The corners' centers, each with the quarter turn it draws, clockwise from the top right.
    for (cx, cy), turn in (
        ((x + w - rx, y + ry), 3),
        ((x + w - rx, y + h - ry), 0),
        ((x + rx, y + h - ry), 1),
        ((x + rx, y + ry), 2),
    ):
        for i in range(quarter + 1):
            a = math.pi / 2 * (turn + i / quarter)
            points.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
    return [(points, True)]


def _numbers(text: str | None) -> list[float]:
    return [float(n) for n in NUMBER_RE.findall(text or "")]


def shape_polylines(el: ET.Element) -> list[Polyline]:
    """The outlines of one SVG element, in its own coordinates; [] for one that draws none."""
    tag = el.tag.removeprefix(NS)
    if tag == "path":
        return path_polylines(el.get("d", ""))
    if tag == "circle":
        r = float(el.get("r", 0))
        return _ellipse(float(el.get("cx", 0)), float(el.get("cy", 0)), r, r)
    if tag == "ellipse":
        return _ellipse(float(el.get("cx", 0)), float(el.get("cy", 0)), float(el.get("rx", 0)), float(el.get("ry", 0)))
    if tag == "rect":
        return _rect(el)
    if tag == "line":
        return [
            (
                [(float(el.get("x1", 0)), float(el.get("y1", 0))), (float(el.get("x2", 0)), float(el.get("y2", 0)))],
                False,
            )
        ]
    if tag in ("polyline", "polygon"):
        n = _numbers(el.get("points"))
        points = [(n[i], n[i + 1]) for i in range(0, len(n) - 1, 2)]
        return [(points, tag == "polygon")] if len(points) >= 2 else []
    return []


def group_polylines(group: ET.Element, matrix: Matrix) -> list[Polyline]:
    """Every outline drawn in group, mapped by matrix and the transforms within."""
    out = []
    for child in group:
        tag = child.tag.removeprefix(NS) if isinstance(child.tag, str) else ""
        if tag in SKIPPED or not tag:
            continue
        m = multiply(matrix, parse_transform(child.get("transform")))
        if tag in ("g", "a", "switch"):
            out += group_polylines(child, m)
        else:
            out += [([apply(m, p) for p in points], closed) for points, closed in shape_polylines(child)]
    return out


def page_mm(page: dict) -> tuple[float, float]:
    """The page template.json asks for, width and height in mm, orientation applied. As in the
    app, a custom size is taken in portrait, then turned by the orientation, or, without one,
    left as given."""
    size = page.get("size")
    orientation = page.get("orientation")
    if isinstance(size, list) and len(size) == 2 and all(isinstance(v, (int, float)) and v > 0 for v in size):
        w, h = sorted((float(size[0]), float(size[1])))
        if orientation is None:
            orientation = "landscape" if size[0] > size[1] else "portrait"
    elif size in PAGES:
        w, h = PAGES[size]
    else:
        raise Error(f"page size {size!r} is not one of {', '.join(PAGES)} or [width, height] in mm")
    return (h, w) if orientation == "landscape" else (w, h)


def elements(folder: Path) -> tuple[dict, list[tuple[str, str, list[Polyline]]], float, float]:
    """template.json, then each element's kind, color and outlines in mm on the template's
    frame (in drawing order: holes first, the outline last; without the optional holes a new
    project leaves out), and the frame's size in mm."""
    config = json.loads((folder / "template.json").read_text(encoding="utf-8"))
    svg = ET.parse(folder / "template.svg").getroot()
    base, width, height = frame(svg)
    parents = {child: parent for parent in svg.iter() for child in parent}
    groups = {g.get("id"): g for g in svg.iter(f"{NS}g")}
    drawn = []
    for e in config.get("elements", []):
        group = groups.get(e.get("id"))
        if group is None or (e.get("optional") is True and e.get("off_by_default") is True):
            continue
        # The transforms of its ancestors, from the root down, then its own.
        chain = [group]
        while chain[-1] in parents:
            chain.append(parents[chain[-1]])
        m = base
        for node in reversed(chain):
            m = multiply(m, parse_transform(node.get("transform")))
        color = e.get("color") or DEFAULT_COLORS.get(e.get("kind"), DEFAULT_COLORS["holes"])
        drawn.append((e.get("kind"), color, group_polylines(group, m)))
    drawn.sort(key=lambda d: d[0] == "outline")
    return config, drawn, width, height


def blank(folder: Path) -> bytes:
    """A thumbnail of the template's page with nothing drawn on it (an A4 in landscape when its
    page can't be read), for a preview of a template whose own thumbnail can't be drawn."""
    try:
        config = json.loads((Path(folder) / "template.json").read_text(encoding="utf-8"))
        page = page_mm(config.get("page") or {})
        if not all(MIN_PAGE_MM <= side <= MAX_PAGE_MM for side in page):
            raise Error(f"page size {page} is out of range")
    except (OSError, ValueError, TypeError, AttributeError, Error):
        page = page_mm({"size": "A4", "orientation": "landscape"})
    return _jpeg([], page, 0, 0)


def draw(folder: Path) -> bytes:
    """The thumbnail of the template in folder, as JPEG bytes."""
    config, drawn, width, height = elements(Path(folder))
    return _jpeg(drawn, page_mm(config.get("page") or {}), width, height)


def _jpeg(
    drawn: list[tuple[str, str, list[Polyline]]], page: tuple[float, float], width: float, height: float
) -> bytes:
    """The thumbnail: the page, the elements drawn centered on it, as JPEG bytes."""
    from PIL import Image, ImageDraw

    pw, ph = page
    scale = WIDTH * SUPERSAMPLE / pw
    ox, oy = (pw - width) / 2, (ph - height) / 2
    image = Image.new("RGB", (WIDTH * SUPERSAMPLE, round(ph * scale)), PAGE_COLOR)
    pen = ImageDraw.Draw(image)
    line = round(LINE_PX * SUPERSAMPLE)
    for _kind, color, polylines in drawn:
        for points, closed in polylines:
            px = [((x + ox) * scale, (y + oy) * scale) for x, y in points]
            if closed:
                px.append(px[0])
            pen.line(px, fill=color, width=line, joint="curve")
    image = image.resize((WIDTH, round(ph * WIDTH / pw)), Image.Resampling.LANCZOS)
    ImageDraw.Draw(image).rectangle((0, 0, image.width - 1, image.height - 1), outline=EDGE_COLOR)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=QUALITY, optimize=True)
    return out.getvalue()


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("usage: thumbnail.py TEMPLATE_FOLDER OUT.jpg")
    try:
        data = draw(Path(sys.argv[1]))
    except (Error, OSError, ValueError, ET.ParseError) as e:
        sys.exit(f"thumbnail: {e}")
    Path(sys.argv[2]).write_bytes(data)
    print(f"{sys.argv[2]}: {len(data)} bytes")


if __name__ == "__main__":
    main()
