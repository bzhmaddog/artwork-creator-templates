"""Tests of scripts/thumbnail.py: reading SVG shapes, transforms and units, and drawing."""

import io
import json
import math
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import thumbnail

NS = 'xmlns="http://www.w3.org/2000/svg"'


def close(a, b, places=6):
    return all(abs(x - y) < 10**-places for x, y in zip(a, b, strict=True))


class PathTest(unittest.TestCase):
    def test_lines_absolute_and_relative(self):
        self.assertEqual(
            thumbnail.path_polylines("M0 0h10v10H0z m20 0 l5 5 5-5"),
            [([(0, 0), (10, 0), (10, 10), (0, 10)], True), ([(20, 0), (25, 5), (30, 0)], False)],
        )

    def test_pairs_after_a_moveto_are_lines(self):
        self.assertEqual(thumbnail.path_polylines("m1 1 2 0 0 2"), [([(1, 1), (3, 1), (3, 3)], False)])

    def test_numbers_without_separators(self):
        self.assertEqual(thumbnail.path_polylines("M.5.5L1e1-2.5")[0][0], [(0.5, 0.5), (10, -2.5)])

    def test_curves_end_where_they_should(self):
        points = thumbnail.path_polylines("M0,0 C1 1 2 2 3 3 S5 5 6 6 Q7 7 8 8 T10 10")[0][0]
        self.assertEqual(points[-1], (10, 10))
        self.assertEqual(len(points), 1 + 4 * thumbnail.CURVE_PIECES)

    def test_a_half_circle_arc(self):
        points = thumbnail.path_polylines("M0 0 A5 5 0 0 1 10 0")[0][0]
        self.assertEqual(points[-1], (10, 0))
        # Sweep flag 1: through y = -5, the top in SVG coordinates.
        self.assertAlmostEqual(min(p[1] for p in points), -5, places=1)
        self.assertTrue(all(abs(math.hypot(x - 5, y) - 5) < 1e-6 for x, y in points))

    def test_arc_flags_may_touch_numbers(self):
        points = thumbnail.path_polylines("M0 0a5 5 0 1010 0")[0][0]
        self.assertTrue(close(points[-1], (10, 0)))
        self.assertAlmostEqual(max(p[1] for p in points), 5, places=1)

    def test_bad_paths(self):
        for d in ("10 10", "M10", "M0 0 A1 1 0 2 0 1 1"):
            with self.assertRaises(thumbnail.Error):
                thumbnail.path_polylines(d)


class ShapeTest(unittest.TestCase):
    def el(self, xml):
        return ET.fromstring(xml.replace(" ", f" {NS} ", 1))

    def test_basic_shapes(self):
        self.assertEqual(
            len(thumbnail.shape_polylines(self.el('<circle cx="5" cy="5" r="2"/>'))[0][0]), thumbnail.TURN_PIECES
        )
        self.assertEqual(thumbnail.shape_polylines(self.el('<rect x="1" y="2" width="3" height="4"/>')),
                         [([(1, 2), (4, 2), (4, 6), (1, 6)], True)])  # fmt: skip
        self.assertEqual(
            thumbnail.shape_polylines(self.el('<line x1="0" y1="0" x2="1" y2="1"/>')), [([(0, 0), (1, 1)], False)]
        )
        self.assertEqual(thumbnail.shape_polylines(self.el('<polygon points="0,0 1,0 1,1"/>'))[0][1], True)
        self.assertEqual(thumbnail.shape_polylines(self.el('<text x="1">Hi</text>')), [])

    def test_a_rounded_rect_stays_in_its_box(self):
        [(points, closed)] = thumbnail.shape_polylines(self.el('<rect x="0" y="0" width="10" height="6" rx="2"/>'))
        self.assertTrue(closed)
        self.assertTrue(all(-1e-9 <= x <= 10 + 1e-9 and -1e-9 <= y <= 6 + 1e-9 for x, y in points))
        self.assertNotIn((0, 0), points)


class TransformTest(unittest.TestCase):
    def test_operations_compose_right_to_left(self):
        m = thumbnail.parse_transform("translate(10) rotate(90 5 5)")
        self.assertTrue(close(thumbnail.apply(m, (5, 0)), (20, 5)))

    def test_matrix_scale_skew(self):
        self.assertEqual(thumbnail.parse_transform("matrix(1 0 0 1 3 4)"), (1, 0, 0, 1, 3, 4))
        self.assertEqual(thumbnail.apply(thumbnail.parse_transform("scale(2)"), (1, 1)), (2, 2))
        self.assertTrue(close(thumbnail.apply(thumbnail.parse_transform("skewX(45)"), (0, 1)), (1, 1)))

    def test_bad_transforms(self):
        with self.assertRaises(thumbnail.Error):
            thumbnail.parse_transform("matrix(1 2)")


class UnitsTest(unittest.TestCase):
    def test_lengths(self):
        self.assertEqual(thumbnail.length_mm("10mm"), 10)
        self.assertAlmostEqual(thumbnail.length_mm("96") or 0, 25.4)
        self.assertAlmostEqual(thumbnail.length_mm("1in") or 0, 25.4)
        self.assertIsNone(thumbnail.length_mm("50%"))
        self.assertIsNone(thumbnail.length_mm(None))

    def test_frames(self):
        m, w, h = thumbnail.frame(ET.fromstring(f'<svg {NS} width="200mm" height="100mm" viewBox="0 0 400 200"/>'))
        self.assertEqual((w, h), (200, 100))
        self.assertEqual(thumbnail.apply(m, (400, 200)), (200, 100))
        m, w, _ = thumbnail.frame(ET.fromstring(f'<svg {NS} width="96px" height="96px"/>'))
        self.assertAlmostEqual(w, 25.4)
        with self.assertRaises(thumbnail.Error):
            thumbnail.frame(ET.fromstring(f"<svg {NS}/>"))

    def test_pages(self):
        self.assertEqual(thumbnail.page_mm({"size": "A4", "orientation": "landscape"}), (297, 210))
        self.assertEqual(thumbnail.page_mm({"size": "A4", "orientation": "portrait"}), (210, 297))
        self.assertEqual(thumbnail.page_mm({"size": [100, 50], "orientation": "landscape"}), (100, 50))
        self.assertEqual(thumbnail.page_mm({"size": [50, 100], "orientation": "landscape"}), (100, 50))
        self.assertEqual(thumbnail.page_mm({"size": [100, 50], "orientation": "portrait"}), (50, 100))
        self.assertEqual(thumbnail.page_mm({"size": [100, 50]}), (100, 50))
        with self.assertRaises(thumbnail.Error):
            thumbnail.page_mm({"size": "B5"})


class DrawTest(unittest.TestCase):
    def template(self, svg, elements):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        config = {
            "name": "T",
            "version": "1.0",
            "page": {"size": "A4", "orientation": "landscape"},
            "elements": elements,
        }
        (folder / "template.json").write_text(json.dumps(config))
        (folder / "template.svg").write_text(svg)
        return folder

    def test_elements_in_order_with_their_transforms(self):
        svg = f"""<svg {NS} width="100mm" height="50mm" viewBox="0 0 100 50">
          <g transform="translate(10 0)"><g id="holes"><circle cx="0" cy="25" r="5"/></g></g>
          <g id="outline"><rect width="100" height="50"/></g>
          <g id="ignored"><circle cx="1" cy="1" r="1"/></g>
        </svg>"""
        folder = self.template(
            svg, [{"kind": "outline", "id": "outline"}, {"kind": "holes", "id": "holes", "color": "#123456"}]
        )
        _, drawn, w, h = thumbnail.elements(folder)
        self.assertEqual((w, h), (100, 50))
        self.assertEqual([(k, c) for k, c, _ in drawn], [("holes", "#123456"), ("outline", "#ff00ff")])
        hole = drawn[0][2][0][0]
        self.assertAlmostEqual(min(x for x, _ in hole), 5)

    def test_optional_holes_off_by_default_arent_drawn(self):
        svg = f"""<svg {NS} width="100mm" height="50mm" viewBox="0 0 100 50">
          <g id="on"><circle cx="10" cy="25" r="5"/></g>
          <g id="off"><circle cx="30" cy="25" r="5"/></g>
          <g id="outline"><rect width="100" height="50"/></g>
        </svg>"""
        folder = self.template(
            svg,
            [
                {"kind": "outline", "id": "outline"},
                {"kind": "holes", "id": "on", "color": "#111111", "optional": True},
                {"kind": "holes", "id": "off", "color": "#222222", "optional": True, "off_by_default": True},
            ],
        )
        _, drawn, _, _ = thumbnail.elements(folder)
        self.assertEqual([c for _, c, _ in drawn], ["#111111", "#ff00ff"])

    def test_a_blank_thumbnail_of_the_page(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow isn't installed")
        folder = self.template(f'<svg {NS} width="10mm" height="10mm"/>', [])
        with Image.open(io.BytesIO(thumbnail.blank(folder))) as image:
            self.assertEqual(image.size, (thumbnail.WIDTH, round(210 * thumbnail.WIDTH / 297)))

    def test_a_jpeg_as_wide_as_the_thumbnail(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow isn't installed")
        svg = f'<svg {NS} width="100mm" height="50mm" viewBox="0 0 100 50">'
        svg += '<g id="o"><rect width="100" height="50"/></g></svg>'
        data = thumbnail.draw(self.template(svg, [{"kind": "outline", "id": "o"}]))
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (thumbnail.WIDTH, round(210 * thumbnail.WIDTH / 297)))
            # The page is white where nothing is drawn.
            pixel = image.getpixel((thumbnail.WIDTH // 2, 20))
            self.assertIsInstance(pixel, tuple)
            self.assertGreater(min(pixel), 240)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
