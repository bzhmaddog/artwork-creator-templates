"""Tests of scripts/controllers.py: the schema validator, the database's rules, fix and build."""

import contextlib
import datetime
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

import controllers

TODAY = datetime.date(2026, 6, 1)


def model(mid, **changes):
    m = {
        "id": mid,
        "name": "Stick",
        "type": "arcade_stick",
        "platforms": ["PC"],
        "year": 2020,
        "notes": None,
        "sources": ["https://example.com/stick"],
        "last_checked": "2026-05-01",
    }
    m.update(changes)
    return m


def vendor(vid="acme", models=None, **changes):
    v = {"id": vid, "name": "Acme", "country": "US", "models": models or [model(f"{vid}-stick")]}
    v.update(changes)
    return v


class Database:
    """A copy of the repository's schemas, with the vendor files given."""

    def __init__(self, test, *vendors, raw=None):
        self.root = Path(tempfile.mkdtemp())
        test.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(controllers.DATABASE / "schema", self.root / "schema")
        (self.root / "vendors").mkdir()
        for v in vendors:
            self.write(f"{v['id']}.json", controllers.canonical(v))
        for name, text in (raw or {}).items():
            self.write(name, text)

    def write(self, name, text):
        (self.root / "vendors" / name).write_text(text, encoding="utf-8")

    def problems(self):
        return controllers.problems(self.root, TODAY)


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = controllers.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class RepositoryTest(unittest.TestCase):
    def test_the_database_is_valid(self):
        self.assertEqual(controllers.problems(controllers.DATABASE), [])

    def test_the_published_file_passes_its_schema(self):
        data = controllers.merged(controllers.DATABASE)
        self.assertEqual(controllers.merged_problems(controllers.DATABASE, data), [])


class SchemaTest(unittest.TestCase):
    def errors(self, schema, value):
        return list(controllers.Schema(schema).errors(value))

    def test_types(self):
        self.assertEqual(self.errors({"type": "integer"}, 1), [])
        self.assertEqual(len(self.errors({"type": "integer"}, True)), 1)
        self.assertEqual(len(self.errors({"type": "integer"}, 1.5)), 1)
        self.assertEqual(self.errors({"type": ["string", "null"]}, None), [])
        self.assertEqual(self.errors({"type": "number", "minimum": 1, "maximum": 2}, 1.5), [])
        self.assertEqual(len(self.errors({"type": "number", "minimum": 1, "maximum": 2}, 3)), 1)
        self.assertEqual(len(self.errors({"minimum": 1}, 0)), 1)
        self.assertEqual(self.errors({"type": "boolean"}, False), [])

    def test_objects(self):
        schema = {
            "type": "object",
            "required": ["a"],
            "additionalProperties": False,
            "properties": {"a": {"type": "string", "minLength": 1}},
        }
        self.assertEqual(self.errors(schema, {"a": "x"}), [])
        self.assertEqual(
            self.errors(schema, {"a": "", "b": 1}),
            [("a", "'' is too short"), ("(root)", "'b' is not an allowed property")],
        )
        self.assertEqual(self.errors(schema, {}), [("(root)", "'a' is a required property")])
        self.assertEqual(self.errors({"additionalProperties": {"type": "integer"}}, {"x": "y"})[0][0], "x")
        self.assertEqual(self.errors({"additionalProperties": True}, {"x": "y"}), [])

    def test_arrays(self):
        schema: dict[str, Any] = {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"enum": [1, 2]}}
        self.assertEqual(self.errors(schema, [1, 2]), [])
        self.assertEqual(len(self.errors(schema, [])), 1)
        self.assertEqual(len(self.errors(schema, [1, 1])), 1)
        self.assertEqual(self.errors(schema, [3]), [("0", "3 is not one of the allowed values")])
        self.assertEqual(self.errors({"items": False}, [1]), [("0", "is not allowed")])

    def test_strings(self):
        self.assertEqual(self.errors({"pattern": "^a"}, "ab"), [])
        self.assertEqual(len(self.errors({"pattern": "^a"}, "ba")), 1)
        for value, ok in (("2026-02-28", True), ("2026-02-30", False), ("20260228", False)):
            self.assertEqual(self.errors({"format": "date"}, value) == [], ok, value)
        for value, ok in (("https://a.example/x", True), ("not a uri", False), ("nope", False)):
            self.assertEqual(self.errors({"format": "uri"}, value) == [], ok, value)

    def test_references(self):
        schema = {"$defs": {"n": {"type": "integer"}}, "properties": {"a": {"$ref": "#/$defs/n"}}}
        self.assertEqual(self.errors(schema, {"a": 1}), [])
        self.assertEqual(len(self.errors(schema, {"a": "1"})), 1)

    def test_references_to_another_schema_of_its_folder(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        # The other schema's own local references are its own.
        other = {"$defs": {"n": {"type": "integer"}}, "properties": {"a": {"$ref": "#/$defs/n"}}}
        (folder / "other.json").write_text(json.dumps(other), encoding="utf-8")
        schema = controllers.Schema({"$defs": {"n": {"type": "string"}}, "items": {"$ref": "other.json"}}, folder)
        self.assertEqual(list(schema.errors([{"a": 1}])), [])
        self.assertEqual(list(schema.errors([{"a": 1}, {"a": "1"}])), [("1/a", "'1' is not of type integer")])
        for ref in ("missing.json", "../other.json", "other.json#/$defs/n"):
            with self.subTest(ref=ref), self.assertRaises(controllers.Error):
                controllers.Schema({"$ref": ref}, folder)
        # Without its folder, nothing to look in.
        with self.assertRaises(controllers.Error):
            controllers.Schema({"$ref": "other.json"})

    def test_unsupported_schemas_are_refused(self):
        schemas: tuple[dict[str, Any], ...] = (
            {"oneOf": []},
            {"type": "decimal"},
            {"format": "email"},
            {"$ref": "other.json#/x"},
            {"$ref": "#/$defs/missing"},
            {"properties": {"a": 1}},
        )
        for schema in schemas:
            with self.subTest(schema=schema), self.assertRaises(controllers.Error):
                controllers.Schema(schema)


class ProblemsTest(unittest.TestCase):
    def test_a_valid_database(self):
        self.assertEqual(Database(self, vendor(), vendor("zeta")).problems(), [])

    def test_no_vendor(self):
        self.assertEqual(Database(self).problems(), ["vendors: no vendor file"])

    def test_invalid_json(self):
        problems = Database(self, raw={"acme.json": "{"}).problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("acme.json: invalid JSON", problems[0])

    def test_schema_errors(self):
        v = vendor(models=[model("acme-stick", type="gamepad", platforms=["Amiga"], sources=["ftp://x"])])
        problems = Database(self, v).problems()
        self.assertEqual(
            [p.split(":")[1].strip() for p in problems],
            ["models/0/type", "models/0/platforms/0", "models/0/sources/0"],
        )

    def test_a_vendor_that_is_not_an_object(self):
        problems = Database(self, raw={"acme.json": "[]\n"}).problems()
        self.assertEqual(problems, ["vendors/acme.json: (root): [] is not of type object"])

    def test_rules(self):
        v = vendor(
            "acme",
            models=[
                model("acme-b", year=2028),
                model("other-a"),
                model("acme-c", sources=[], last_checked="2026-01-01"),
                model("acme-d", last_checked="2026-07-01"),
                "not a model",
            ],
        )
        db = Database(self, v, raw={"zeta.json": controllers.canonical(vendor("zeta", [model("acme-b")]))})
        db.write("wrong.json", controllers.canonical(vendor("acme-x")))
        problems = db.problems()
        for expected in (
            "acme.json: models/0: year 2028 is too far in the future",
            "acme.json: models/1: id 'other-a' must start with 'acme-'",
            "acme.json: models/2: last_checked is set but sources is empty",
            "acme.json: models/3: last_checked 2026-07-01 is in the future",
            "acme.json: models are not sorted by id",
            "zeta.json: models/0: duplicate id 'acme-b' (also in vendors/acme.json)",
            "zeta.json: models/0: id 'acme-b' must start with 'zeta-'",
            "wrong.json: vendor id 'acme-x' must match the file name 'wrong'",
        ):
            self.assertTrue(any(expected in p for p in problems), (expected, problems))

    def test_canonical_format(self):
        db = Database(self, raw={"acme.json": json.dumps(vendor())})
        self.assertEqual(len(db.problems()), 1)
        self.assertIn("not in the canonical format", db.problems()[0])


class CommandsTest(unittest.TestCase):
    def test_fix_sorts_and_formats(self):
        v = vendor(models=[model("acme-b"), model("acme-a")])
        db = Database(self, raw={"acme.json": json.dumps(v), "broken.json": "{"})
        db.write("zeta.json", controllers.canonical(vendor("zeta")))
        self.assertEqual(controllers.fix(db.root), [db.root / "vendors" / "acme.json"])
        fixed = json.loads((db.root / "vendors" / "acme.json").read_text(encoding="utf-8"))
        self.assertEqual([m["id"] for m in fixed["models"]], ["acme-a", "acme-b"])
        self.assertEqual((db.root / "vendors" / "broken.json").read_text(encoding="utf-8"), "{")

    def test_validate_and_fix_commands(self):
        db = Database(self, raw={"acme.json": json.dumps(vendor())})
        code, _, err = run("--database", str(db.root), "validate")
        self.assertEqual(code, 1)
        self.assertIn("1 problem(s) found", err)
        code, out, _ = run("--database", str(db.root), "fix")
        self.assertEqual(code, 0)
        self.assertIn("fixed vendors/acme.json", out)
        self.assertIn("1 vendors, 1 models (0 never checked against a source)", out)

    def test_build(self):
        db = Database(self, vendor("zeta"), vendor())
        out = db.root / "site" / "controllers.json"
        code, _, _ = run("--database", str(db.root), "build", str(out))
        self.assertEqual(code, 0)
        built = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(built["format"], controllers.FORMAT)
        self.assertEqual([v["id"] for v in built["vendors"]], ["acme", "zeta"])
        self.assertEqual(controllers.merged(db.root, TODAY)["generated"], "2026-06-01")

    def test_build_writes_nothing_that_breaks_the_published_schema(self):
        db = Database(self, vendor())
        out = db.root / "controllers.json"
        broken = {"format": 2, "generated": "today", "vendors": [vendor(), {"id": "x"}]}
        original = controllers.merged
        controllers.merged = lambda database, today=None: broken
        self.addCleanup(setattr, controllers, "merged", original)
        code, _, err = run("--database", str(db.root), "build", str(out))
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())
        for problem in (
            "format: 2 is not one of",
            "generated: 'today' is not a valid date",
            "vendors/1: 'name' is a required",
        ):
            self.assertIn(problem, err)

    def test_build_refuses_an_invalid_database(self):
        db = Database(self, raw={"acme.json": "{"})
        out = db.root / "controllers.json"
        code, _, _ = run("--database", str(db.root), "build", str(out))
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())

    def test_a_missing_schema(self):
        db = Database(self, vendor())
        (db.root / controllers.SCHEMA).unlink()
        code, _, err = run("--database", str(db.root), "validate")
        self.assertEqual(code, 1)
        self.assertIn("vendor.schema.json", err)


if __name__ == "__main__":
    unittest.main()
