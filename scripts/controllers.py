#!/usr/bin/env python3
"""The controllers database: arcade sticks and leverless controllers, by vendor.

Each vendor is a file controllers/vendors/<vendor id>.json, checked against
controllers/schema/vendor.schema.json and by the rules below. The site publishes them merged
into one file, controllers.json (the Pages workflow, make serve), which build checks against
controllers/schema/controllers.schema.json before writing it.

  validate        check every vendor file (CI, make check); exit 1 on any problem
  fix             sort each file's models by id and rewrite it in the canonical format
                  (make fmt), then validate
  build OUT       validate, then write the merged file to OUT once it passes its schema

The rules beyond the schema: a vendor's id is its file's name, a model's id starts with
"<vendor id>-" and is unique in the database, models are sorted by id, a model checked
against sources (last_checked) has sources, last_checked isn't in the future, a year isn't
past next year, and each file is in the canonical format (fix writes it).

Standard library only (Python 3.11+): the schema is checked by a small validator of the
JSON Schema keywords it uses (KEYWORDS). A schema using another keyword is refused rather
than checked in part.
"""

import argparse
import datetime
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "controllers"
VENDORS = "vendors"
SCHEMA = Path("schema") / "vendor.schema.json"
# The published file's schema: what build writes, checked before it is written.
MERGED_SCHEMA = Path("schema") / "controllers.schema.json"
FORMAT = 1

# Keywords that describe a schema without constraining the value.
ANNOTATIONS = frozenset({"$schema", "$id", "$defs", "title", "description"})
KEYWORDS = ANNOTATIONS | {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "uniqueItems",
    "minLength",
    "pattern",
    "enum",
    "$ref",
    "minimum",
    "maximum",
    "format",
}
TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class Error(Exception):
    pass


def is_date(value: str) -> bool:
    if not DATE_RE.fullmatch(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def is_uri(value: str) -> bool:
    parts = urlsplit(value)
    return bool(parts.scheme and (parts.netloc or parts.path)) and not any(c.isspace() for c in value)


FORMATS = {"date": is_date, "uri": is_uri}


class Schema:
    """A JSON Schema (draft 2020-12) limited to KEYWORDS, with local $refs ("#/$defs/...")
    and, given the folder it is in, $refs to another whole schema of that folder
    ("vendor.schema.json")."""

    def __init__(self, root: dict[str, Any], folder: Path | None = None):
        self.root = root
        self.folder = folder
        self._others: dict[str, Schema] = {}
        self._check(root, "#")

    def _check(self, node: Any, where: str) -> None:
        if isinstance(node, bool):
            return
        if not isinstance(node, dict):
            raise Error(f"schema {where}: not a schema")
        unknown = sorted(set(node) - KEYWORDS)
        if unknown:
            raise Error(f"schema {where}: unsupported keyword(s) {', '.join(unknown)}")
        for t in [node["type"]] if isinstance(node.get("type"), str) else node.get("type", []):
            if t not in TYPES:
                raise Error(f"schema {where}: unsupported type {t!r}")
        if "format" in node and node["format"] not in FORMATS:
            raise Error(f"schema {where}: unsupported format {node['format']!r}")
        if "$ref" in node:
            self._target(node["$ref"])
        for key in ("properties", "$defs"):
            for name, sub in node.get(key, {}).items():
                self._check(sub, f"{where}/{key}/{name}")
        for key in ("items", "additionalProperties"):
            if key in node:
                self._check(node[key], f"{where}/{key}")

    def _target(self, ref: str) -> "tuple[Schema, Any]":
        """The schema `ref` points to: the one holding it (whose own local $refs it
        follows) and its node."""
        if ref.startswith("#/"):
            return self, self._resolve(ref)
        if self.folder is None or "#" in ref or "/" in ref or "\\" in ref or not ref.endswith(".json"):
            raise Error(f"schema: only local references and whole schemas of its folder are supported, not {ref!r}")
        if ref not in self._others:
            try:
                root = json.loads((self.folder / ref).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                raise Error(f"schema: {ref!r}: {e}") from e
            self._others[ref] = Schema(root, self.folder)
        other = self._others[ref]
        return other, other.root

    def _resolve(self, ref: str) -> Any:
        node: Any = self.root
        for part in ref[2:].split("/"):
            if not isinstance(node, dict) or part not in node:
                raise Error(f"schema: {ref!r} not found")
            node = node[part]
        return node

    def errors(self, value: Any, schema: Any = None, path: tuple[Any, ...] = ()) -> Iterator[tuple[str, str]]:
        """(path, message) for each way value breaks the schema, path as "models/3/year"."""
        node = self.root if schema is None else schema
        where = "/".join(str(p) for p in path) or "(root)"
        if node is True:
            return
        if node is False:
            yield where, "is not allowed"
            return
        if "$ref" in node:
            owner, target = self._target(node["$ref"])
            yield from owner.errors(value, target, path)
        if "type" in node:
            types = [node["type"]] if isinstance(node["type"], str) else node["type"]
            if not any(TYPES[t](value) for t in types):
                yield where, f"{value!r} is not of type {' or '.join(types)}"
                return
        if "enum" in node and value not in node["enum"]:
            yield where, f"{value!r} is not one of the allowed values"
        if isinstance(value, dict):
            yield from self._object_errors(value, node, path, where)
        elif isinstance(value, list):
            yield from self._array_errors(value, node, path, where)
        elif isinstance(value, str):
            yield from self._string_errors(value, node, where)
        elif TYPES["number"](value):
            if "minimum" in node and value < node["minimum"]:
                yield where, f"{value!r} is less than the minimum of {node['minimum']}"
            if "maximum" in node and value > node["maximum"]:
                yield where, f"{value!r} is more than the maximum of {node['maximum']}"

    def _object_errors(self, value: dict, node: dict, path: tuple, where: str) -> Iterator[tuple[str, str]]:
        for name in node.get("required", []):
            if name not in value:
                yield where, f"{name!r} is a required property"
        properties = node.get("properties", {})
        for name, item in value.items():
            if name in properties:
                yield from self.errors(item, properties[name], (*path, name))
            elif node.get("additionalProperties") is False:
                yield where, f"{name!r} is not an allowed property"
            elif "additionalProperties" in node:
                yield from self.errors(item, node["additionalProperties"], (*path, name))

    def _array_errors(self, value: list, node: dict, path: tuple, where: str) -> Iterator[tuple[str, str]]:
        if len(value) < node.get("minItems", 0):
            yield where, f"has fewer than {node['minItems']} item(s)"
        if node.get("uniqueItems"):
            seen = set()
            for item in value:
                key = json.dumps(item, sort_keys=True)
                if key in seen:
                    yield where, f"{item!r} is listed more than once"
                seen.add(key)
        if "items" in node:
            for i, item in enumerate(value):
                yield from self.errors(item, node["items"], (*path, i))

    @staticmethod
    def _string_errors(value: str, node: dict, where: str) -> Iterator[tuple[str, str]]:
        if len(value) < node.get("minLength", 0):
            yield where, f"{value!r} is too short"
        if "pattern" in node and not re.search(node["pattern"], value):
            yield where, f"{value!r} does not match {node['pattern']!r}"
        if "format" in node and not FORMATS[node["format"]](value):
            yield where, f"{value!r} is not a valid {node['format']}"


def canonical(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def load_vendors(database: Path) -> list[tuple[Path, str, Any]]:
    """(file, text, data) of each vendor file, sorted by name; data is the JSONDecodeError
    when the file isn't JSON."""
    out: list[tuple[Path, str, Any]] = []
    for f in sorted((database / VENDORS).glob("*.json")):
        text = f.read_text(encoding="utf-8")
        try:
            out.append((f, text, json.loads(text)))
        except json.JSONDecodeError as e:
            out.append((f, text, e))
    return out


def load_schema(database: Path, name: Path = SCHEMA) -> Schema:
    path = database / name
    try:
        return Schema(json.loads(path.read_text(encoding="utf-8")), path.parent)
    except (OSError, json.JSONDecodeError) as e:
        raise Error(f"{name.as_posix()}: {e}") from e


def fix(database: Path) -> list[Path]:
    """Sorts each vendor file's models by id and rewrites it in the canonical format; the
    files changed. Files that aren't JSON are left for validate to report."""
    changed = []
    for f, text, data in load_vendors(database):
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("models"), list):
            data["models"].sort(key=lambda m: str(m.get("id", "")) if isinstance(m, dict) else "")
        new = canonical(data)
        if new != text:
            f.write_text(new, encoding="utf-8")
            changed.append(f)
    return changed


def model_problems(rel: str, vid: Any, i: int, m: dict, today: datetime.date) -> Iterator[str]:
    mid = str(m.get("id", ""))
    if isinstance(vid, str) and not mid.startswith(f"{vid}-"):
        yield f"{rel}: models/{i}: id {mid!r} must start with '{vid}-'"
    checked = m.get("last_checked")
    if checked and not m.get("sources"):
        yield f"{rel}: models/{i}: last_checked is set but sources is empty"
    if isinstance(checked, str) and is_date(checked) and checked > today.isoformat():
        yield f"{rel}: models/{i}: last_checked {checked} is in the future"
    year = m.get("year")
    if isinstance(year, int) and not isinstance(year, bool) and year > today.year + 1:
        yield f"{rel}: models/{i}: year {year} is too far in the future"


def problems(database: Path, today: datetime.date | None = None) -> list[str]:
    """Everything wrong in the database, one line each; empty when it is valid."""
    today = today or datetime.date.today()
    schema = load_schema(database)
    vendors = load_vendors(database)
    errors: list[str] = []
    if not vendors:
        errors.append(f"{VENDORS}: no vendor file")
    seen: dict[str, str] = {}
    for f, text, data in vendors:
        rel = f.relative_to(database).as_posix()
        if isinstance(data, json.JSONDecodeError):
            errors.append(f"{rel}: invalid JSON: {data}")
            continue
        errors.extend(f"{rel}: {where}: {message}" for where, message in schema.errors(data))
        if not isinstance(data, dict):
            continue
        vid = data.get("id")
        if vid != f.stem:
            errors.append(f"{rel}: vendor id {vid!r} must match the file name {f.stem!r}")
        models = data.get("models")
        ids = []
        for i, m in enumerate(models if isinstance(models, list) else []):
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id", ""))
            ids.append(mid)
            if mid in seen:
                errors.append(f"{rel}: models/{i}: duplicate id {mid!r} (also in {seen[mid]})")
            else:
                seen[mid] = rel
            errors.extend(model_problems(rel, vid, i, m, today))
        if ids != sorted(ids):
            errors.append(f"{rel}: models are not sorted by id (make fmt sorts them)")
        if text != canonical(data):
            errors.append(f"{rel}: not in the canonical format (make fmt rewrites it)")
    return errors


def merged(database: Path, today: datetime.date | None = None) -> dict[str, Any]:
    """The published file: every vendor, in file name order. The database must be valid."""
    return {
        "format": FORMAT,
        "generated": (today or datetime.date.today()).isoformat(),
        "vendors": [data for _, _, data in load_vendors(database)],
    }


def summary(database: Path) -> str:
    vendors = [data for _, _, data in load_vendors(database)]
    models = [m for v in vendors for m in v["models"]]
    unchecked = sum(1 for m in models if not m["last_checked"])
    return f"{len(vendors)} vendors, {len(models)} models ({unchecked} never checked against a source)"


def cmd_validate(args: argparse.Namespace) -> None:
    errors = problems(args.database)
    if errors:
        raise Error("\n".join(errors) + f"\n\n{len(errors)} problem(s) found")
    print(f"ok: controllers database, {summary(args.database)}")


def cmd_fix(args: argparse.Namespace) -> None:
    for f in fix(args.database):
        print(f"fixed {f.relative_to(args.database).as_posix()}")
    cmd_validate(args)


def merged_problems(database: Path, data: Any) -> list[str]:
    """How the published file `data` breaks its schema, one line each."""
    schema = load_schema(database, MERGED_SCHEMA)
    return [f"{MERGED_SCHEMA.as_posix()}: {where}: {message}" for where, message in schema.errors(data)]


def cmd_build(args: argparse.Namespace) -> None:
    cmd_validate(args)
    data = merged(args.database)
    # The file the app and the page read: never written unless it is what they expect.
    errors = merged_problems(args.database, data)
    if errors:
        raise Error("\n".join(errors) + "\n\nthe merged file breaks its schema: not written")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(canonical(data), encoding="utf-8")
    print(f"built {out}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database", type=Path, default=DATABASE, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    sub.add_parser("fix").set_defaults(fn=cmd_fix)
    s = sub.add_parser("build")
    s.add_argument("out", help="file to write the merged database to")
    s.set_defaults(fn=cmd_build)
    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except Error as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
