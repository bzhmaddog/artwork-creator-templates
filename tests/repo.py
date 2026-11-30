"""A throwaway template repository for the tests: template folders and a templates.json in
a temporary folder, with template_index pointed at it."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import template_index

SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="200mm" height="100mm" viewBox="0 0 200 100">
  <g id="outline"><rect x="1" y="1" width="198" height="98" rx="5"/></g>
  <g id="buttons"><circle cx="50" cy="50" r="12"/><circle cx="100" cy="50" r="12"/></g>
</svg>
"""


def config(**extra):
    c = {
        "name": "Pad",
        "vendor": "Acme",
        "description": "A test pad",
        "version": "1.0",
        "page": {"size": "A4", "orientation": "landscape"},
        "elements": [
            {"kind": "outline", "id": "outline", "name": "Outline", "color": "#ff00ff"},
            {"kind": "holes", "id": "buttons", "name": "Buttons", "color": "#00aaff"},
        ],
    }
    c.update(extra)
    return {k: v for k, v in c.items() if v is not None}


def release_version(template_id, version, **extra):
    """A version as the index has it, with files on the GitHub Release of its tag."""
    tag = f"{template_id}-{version}"
    base = f"https://github.com/o/r/releases/download/{tag}"
    v = {
        "version": version,
        "released": "2026-01-01",
        "thumbnail": {"url": f"{base}/thumbnail.jpg", "sha256": "0" * 64, "size": 10},
        "file": {"url": f"{base}/{template_id}.zip", "sha256": "1" * 64, "size": 20},
    }
    v.update(extra)
    return {k: x for k, x in v.items() if x is not None}


def index_entry(template_id="acme-pad", versions=("1.0",), **extra):
    e = {"id": template_id, "name": "Pad", "vendor": "Acme", "description": "A test pad"}
    e["latest"] = max(versions, key=template_index.version_key)
    e["versions"] = [release_version(template_id, v) for v in versions]
    e.update(extra)
    return {k: v for k, v in e.items() if v is not None}


class RepoTestCase(unittest.TestCase):
    """Each test gets an empty repository at self.root, which template_index works on."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "templates").mkdir()
        self.write_index([])
        for name, value in (
            ("ROOT", self.root),
            ("TEMPLATES", self.root / "templates"),
            ("INDEX", self.root / "templates.json"),
        ):
            patcher = mock.patch.object(template_index, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, path, text):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def write_index(self, templates):
        self.write("templates.json", json.dumps({"format": 1, "name": "Test", "templates": templates}, indent=2))

    def read_index(self):
        return json.loads((self.root / "templates.json").read_text(encoding="utf-8"))

    def add_template(self, template_id="acme-pad", svg=SVG, **extra):
        self.write(f"templates/{template_id}/template.json", json.dumps(config(**extra)))
        if svg is not None:
            self.write(f"templates/{template_id}/template.svg", svg)
        return self.root / "templates" / template_id
