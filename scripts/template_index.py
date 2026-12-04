#!/usr/bin/env python3
"""The template index (templates.json) and the releases it points to.

Each template is a folder of templates/ named by its id (lowercase letters, digits and
hyphens), as the app reads a template: a template.json describing its elements and a
template.svg drawing them, plus the template editor's reference when template.json names
one, and optionally a README.md. Its version is template.json's, "x.y" as the app requires.
template.json's name, vendor, model and description are copied into the index by each release, and
its engines ({"app": ">=0.24.0"}, when it needs a newer app) and "verified" into the version.
sync-details copies the details, and a "verified": true, without a new version; mark-verified
sets or removes a version's "verified" in the index.

A release is a tag <id>-<x.y>; its message becomes the version's "changes". The Release
workflow (.github/workflows/release.yml) uses these commands:

  resolve TAG          check the tag against the template and print what to release, as
                       key=value lines for $GITHUB_OUTPUT
  build TAG --out DIR  the release's files in DIR: <id>.zip (the template, as the app
                       exports it) and thumbnail.jpg (drawn by thumbnail.py)
  prepare TAG ...      hash those files and write the template's index entry
  verify ENTRY         download every file of an entry and check its size and SHA-256
  unpublished TAG      fail if the tag's GitHub Release is already published
  publish TAG ... FILE...  put the files on the tag's GitHub Release (gh), then publish it
  merge ENTRY          add an entry's version to templates.json
  pull-request TAG ENTRY ...  merge, validate and commit the entry on its own branch, push
                       it and open a pull request for it (git, gh)

The Template authors workflow (.github/workflows/authors.yml) uses:

  ping-authors --repo R --pr N --base B --author A [--skip LOGIN...]
                       ask the authors of the templates a pull request changes to review it,
                       in a comment that mentions them (gh)

and the others:

  validate             check every template and templates.json (CI, make check)
  sync-details         copy the released templates' details and "verified" from template.json
                       into templates.json (make sync-details)
  mark-verified TEMPLATE [--version V] [--undo]
                       mark a released version verified in templates.json, or no longer
                       (make mark-verified)
  version TEMPLATE     print a template's version (make tag)
  site-assets OUT      download the thumbnail of every version in templates.json into
                       OUT/thumbnails/<id>-<version>.jpg, checked (the Pages workflow)
  preview OUT          the browsing page of the working tree's templates in OUT, with
                       their zips and thumbnails, released or not (make serve)
  serve DIR [--port N] serve DIR at http://127.0.0.1:N/, telling browsers not to cache
                       anything, so a page changed and built again shows at once (make serve)

Standard library only (Python 3.11+), except build and preview, which draw thumbnails with
Pillow (thumbnail.py).
"""

import argparse
import contextlib
import datetime
import functools
import hashlib
import http.server
import io
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "templates.json"
TEMPLATES = ROOT / "templates"
SITE = ROOT / "site"
CONFIG = "template.json"
DRAWING = "template.svg"
THUMBNAIL = "thumbnail.jpg"
README = "README.md"
SVG_NS = "{http://www.w3.org/2000/svg}"
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
VERSION_RE = re.compile(r"^\d+\.\d+$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*-\d+\.\d+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# A version requirement in Cargo's syntax, as the app reads engines.app (the semver crate's
# VersionReq): comma-separated comparators such as ">=0.24", "^1.2.3", "~1.2", "1.*" or "*".
_NUM, _ANY = r"(?:0|[1-9]\d*)", r"(?:\*|x|X)"
_PRE = r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)"
_PART = rf"(?:{_NUM}|{_ANY})"
_COMPARATOR = rf"(?:{_ANY}|(?:>=|<=|[=><~^])?\s*{_NUM}(?:\.{_PART}(?:\.{_PART}{_PRE}?)?)?)"
REQUIREMENT_RE = re.compile(rf"^\s*{_COMPARATOR}(?:\s*,\s*{_COMPARATOR})*\s*$")
# A file of a GitHub Release, <owner>/<repository>/releases/download/<tag>/<file>, and nothing
# else (with no "..": see download).
RELEASE_ASSET_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/releases/download/[\w.-]+/[\w.-]+", re.ASCII)
KINDS = ("outline", "holes")
PAGE_SIZES = ("A5", "A4", "A3", "A2", "Letter", "Legal", "Tabloid")
ORIENTATIONS = ("landscape", "portrait")
# The custom page sizes the app accepts, in mm (CUSTOM_PAGE_RANGE_MM in the app).
CUSTOM_PAGE_MIN_MM, CUSTOM_PAGE_MAX_MM = 20, 1500
# template.json's fields copied into the template's entry in the index.
DETAILS = ("name", "vendor", "model", "description")
# A version's files in the index, and their names on the release.
ASSETS = ("thumbnail", "file")
# Every file of a zip gets this date, so the same template always makes the same zip.
ZIP_DATE = (1980, 1, 1, 0, 0, 0)


class Error(Exception):
    pass


def version_key(v):
    return tuple(int(x) for x in v.split("."))


def is_text(v):
    return isinstance(v, str) and bool(v.strip())


def config_errors(config, svg_groups, folder):
    """Problems with a template.json (config), the ids of template.svg's groups being svg_groups."""
    errors = []
    for k in ("name", "version"):
        if not is_text(config.get(k)):
            errors.append(f"{k} is missing")
    version = config.get("version")
    if is_text(version) and not VERSION_RE.match(version):
        errors.append(f"version {version!r} is not x.y")
    for k in ("vendor", "model", "description"):
        if k in config and not is_text(config[k]):
            errors.append(f"{k} must be a non-empty string")
    # One line each: they go into the index, the page and the Release workflow's outputs.
    for k in DETAILS:
        if is_text(config.get(k)) and ("\n" in config[k] or "\r" in config[k]):
            errors.append(f"{k} must be one line")
    page = config.get("page")
    if not isinstance(page, dict):
        errors.append('page is missing, e.g. {"size": "A4", "orientation": "landscape"}')
    else:
        size = page.get("size")
        custom = (
            isinstance(size, list)
            and len(size) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in size)
        )
        if size not in PAGE_SIZES and not custom:
            errors.append(f"page size {size!r} is not one of {', '.join(PAGE_SIZES)} or [width, height] in mm")
        elif isinstance(size, list) and not all(CUSTOM_PAGE_MIN_MM <= v <= CUSTOM_PAGE_MAX_MM for v in size):
            limits = f"{CUSTOM_PAGE_MIN_MM} to {CUSTOM_PAGE_MAX_MM} mm"
            errors.append(f"page size {size!r}: width and height must be {limits}")
        if page.get("orientation") not in ORIENTATIONS:
            errors.append(f"page orientation {page.get('orientation')!r} is not {' or '.join(ORIENTATIONS)}")
    elements = config.get("elements")
    if not isinstance(elements, list) or not elements:
        errors.append("elements is missing: an outline and the holes, each naming a group of template.svg")
        elements = []
    ids = set()
    for i, e in enumerate(elements):
        where = f"element {i + 1}"
        if not isinstance(e, dict):
            errors.append(f"{where} is not an object")
            continue
        if e.get("kind") not in KINDS:
            errors.append(f"{where}: kind {e.get('kind')!r} is not {' or '.join(KINDS)}")
        group = e.get("id")
        if not is_text(group):
            errors.append(f"{where}: id is missing (the id of its group in template.svg)")
        elif group in ids:
            errors.append(f"{where}: id {group!r} is used twice")
        elif group not in svg_groups:
            errors.append(f"{where}: template.svg has no group with id {group!r}")
        ids.add(group)
        if "name" in e and not is_text(e["name"]):
            errors.append(f"{where}: name must be a non-empty string")
        if "color" in e and not (isinstance(e["color"], str) and COLOR_RE.match(e["color"])):
            errors.append(f"{where}: color {e['color']!r} is not #rrggbb")
    outlines = sum(1 for e in elements if isinstance(e, dict) and e.get("kind") == "outline")
    if elements and outlines != 1:
        errors.append(f"needs exactly one outline element, has {outlines}")
    reference = config.get("reference")
    if reference is not None:
        name = reference.get("file") if isinstance(reference, dict) else None
        if not isinstance(name, str) or not name.strip() or Path(name).name != name or name.startswith("."):
            errors.append("reference.file must be the name of a file in the template's folder")
        elif name in (CONFIG, DRAWING, THUMBNAIL, README):
            errors.append(f"reference.file can't be {name}, one of the template's own files")
        elif not (folder / name).is_file():
            errors.append(f"reference.file {name!r} is not in the folder")
    texts = config.get("texts")
    if texts is not None and not (
        isinstance(texts, dict)
        and all(
            isinstance(t, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in t.items())
            for t in texts.values()
        )
    ):
        errors.append("texts must map language codes to {English text: translation}")
    errors += engines_errors("engines", config)
    # Set by the author when this version was printed and checked; the release copies it.
    if "verified" in config and not isinstance(config["verified"], bool):
        errors.append("verified must be true or false")
    return errors


def engines_errors(where, holder):
    """Problems with holder's optional engines: {"app": a version requirement}, the app versions
    a template works with. A release copies it from template.json into the index, where the
    app offers the version only if it meets it."""
    if "engines" not in holder:
        return []
    engines = holder["engines"]
    if not isinstance(engines, dict) or set(engines) != {"app"}:
        return [f'{where} must be {{"app": "<version requirement>"}}, e.g. {{"app": ">=0.24.0"}}']
    app = engines["app"]
    if not isinstance(app, str) or not REQUIREMENT_RE.match(app):
        return [f"{where}.app {app!r} is not a version requirement, e.g. >=0.24.0"]
    return []


def read_template(folder, strays=None):
    """The template in folder, checked: {id, folder, config, version, files (the names of the
    files it is made of, which its zip holds)}. Raises Error listing every problem. Files that
    aren't the template's are one, unless strays is a list: they are added to it instead."""
    folder = Path(folder)
    name = folder.name
    # Before anything is read: a symlink would make a release read, and publish in its zip,
    # whatever it points to (another file of the runner, its environment in /proc).
    links = [p.name for p in (folder, *folder.iterdir()) if p.is_symlink()]
    if links:
        raise Error(f"{name}: symlinks are not allowed in a template: {', '.join(links)}")
    errors = []
    if not ID_RE.match(name):
        errors.append("its folder name is not an id: lowercase letters, digits and single hyphens")
    try:
        config = json.loads((folder / CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Error(f"{name}: can't read {CONFIG}: {e}") from e
    if not isinstance(config, dict):
        raise Error(f"{name}: {CONFIG} is not an object")
    try:
        svg = ET.parse(folder / DRAWING).getroot()
    except (OSError, ET.ParseError) as e:
        raise Error(f"{name}: can't read {DRAWING}: {e}") from e
    if svg.tag != f"{SVG_NS}svg":
        errors.append(f"{DRAWING} is not an SVG")
    groups = {g.get("id") for g in svg.iter(f"{SVG_NS}g")}
    errors += config_errors(config, groups, folder)
    files = [CONFIG, DRAWING]
    reference = config.get("reference")
    if isinstance(reference, dict) and is_text(reference.get("file")) and (folder / reference["file"]).is_file():
        files.append(reference["file"])
    # Hidden files (.DS_Store, an editor's) are left out, as git ignores them (.gitignore).
    for p in sorted(folder.iterdir()):
        if p.name.startswith(".") or p.name in (*files, THUMBNAIL, README):
            continue
        if strays is not None:
            strays.append(p.name)
        else:
            errors.append(f"{p.name}: not a file of a template ({CONFIG}, {DRAWING}, its reference, {README})")
    if errors:
        raise Error(f"{name}: " + "; ".join(errors))
    return {"id": name, "folder": folder, "config": config, "version": config["version"], "files": sorted(files)}


def template_dirs():
    return (
        sorted(p for p in TEMPLATES.iterdir() if p.is_dir() and not p.name.startswith("."))
        if TEMPLATES.is_dir()
        else []
    )


def parse_tag(tag):
    if not TAG_RE.match(tag):
        raise Error(f"tag {tag!r} is not <template>-<x.y>")
    for folder in sorted(template_dirs(), key=lambda p: -len(p.name)):
        version = tag[len(folder.name) + 1 :]
        if tag.startswith(folder.name + "-") and VERSION_RE.match(version):
            t = read_template(folder)
            if t["version"] != version:
                raise Error(f"tag {tag} but {folder.name}/{CONFIG} says version {t['version']}")
            return t
    raise Error(f"tag {tag!r}: no template folder for it in templates/")


def read_index():
    return json.loads(INDEX.read_text(encoding="utf-8"))


def write_index(index):
    INDEX.write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")  # NOSONAR


def released_versions(template_id):
    for t in read_index()["templates"]:
        if t["id"] == template_id:
            return {v["version"] for v in t["versions"]}
    return set()


def cmd_resolve(args):
    t = parse_tag(args.tag)
    if t["version"] in released_versions(t["id"]):
        raise Error(f"{t['id']} {t['version']} is already in templates.json")
    title = " - ".join(x for x in (t["config"].get("vendor"), t["config"]["name"]) if x)
    for k, v in {"id": t["id"], "version": t["version"], "title": f"{title} {t['version']}"}.items():
        print(f"{k}={v}")


def zip_bytes(t, thumbnail):
    """The template t as a zip, as the app exports one: its files in a folder named by its id,
    with its thumbnail. The same files always make the same bytes."""
    out = io.BytesIO()
    entries = [(name, (t["folder"] / name).read_bytes()) for name in t["files"]] + [(THUMBNAIL, thumbnail)]
    with zipfile.ZipFile(out, "w") as z:
        for name, data in sorted(entries):
            info = zipfile.ZipInfo(f"{t['id']}/{name}", date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return out.getvalue()


def draw_thumbnail(folder):
    import thumbnail

    try:
        return thumbnail.draw(folder)
    except (thumbnail.Error, ValueError, ET.ParseError) as e:
        raise Error(f"{Path(folder).name}: can't draw its thumbnail: {e}") from e


def release_files(t):
    """The files a release publishes: {asset name: bytes}."""
    image = draw_thumbnail(t["folder"])
    return {f"{t['id']}.zip": zip_bytes(t, image), THUMBNAIL: image}


def cmd_build(args):
    t = parse_tag(args.tag)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in release_files(t).items():
        (out / name).write_bytes(data)
        print(f"{out / name}: {len(data)} bytes")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def tag_message(tag):
    """The message of an annotated tag (the version's changes), or None."""

    def git(*a):
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()

    if git("cat-file", "-t", f"refs/tags/{tag}") != "tag":
        return None
    return git("tag", "-l", "--format=%(contents:subject)%0a%0a%(contents:body)", tag).strip() or None


def template_entry(t, files, changes=None, released=None):
    """A template's entry in the index, with one version: t's, with its files
    ({"thumbnail": {url, sha256, size}, "file": {...}})."""
    version = {"version": t["version"], "released": released or datetime.date.today().isoformat()}
    if changes:
        version["changes"] = changes
    if t["config"].get("verified") is True:
        version["verified"] = True
    if "engines" in t["config"]:
        version["engines"] = t["config"]["engines"]
    version.update({k: files[k] for k in ASSETS})
    entry = {"id": t["id"]}
    entry.update({k: t["config"][k] for k in DETAILS if t["config"].get(k)})
    entry["latest"] = t["version"]
    entry["versions"] = [version]
    return entry


def cmd_prepare(args):
    t = parse_tag(args.tag)
    assets = Path(args.assets)
    names = {"thumbnail": THUMBNAIL, "file": f"{t['id']}.zip"}
    files = {}
    for key, name in names.items():
        path = assets / name
        if not path.is_file():
            raise Error(f"{name} missing from {assets}")
        data = path.read_bytes()
        files[key] = {"url": f"{args.base_url.rstrip('/')}/{name}", "sha256": sha256(data), "size": len(data)}
    changes = tag_message(args.tag)
    entry = template_entry(t, files, changes)
    Path(args.out).write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.notes:
        lines = [changes or f"{t['config']['name']} {t['version']}", "", "| File | SHA-256 |", "|---|---|"]
        lines += [f"| {names[k]} | `{f['sha256']}` |" for k, f in files.items()]
        Path(args.notes).write_text("\n".join(lines) + "\n", encoding="utf-8")


def download(url, size, digest):
    """The bytes at url, checked against their size and SHA-256; retried, as a release's
    files may take a moment to be served. Only a GitHub release asset is asked for: the
    index's files are all release assets (validate checks it)."""
    if not RELEASE_ASSET_RE.fullmatch(url) or ".." in url:
        raise Error(f"{url}: not a GitHub release asset")
    for attempt in range(6):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
            break
        except OSError as e:
            if attempt == 5:
                raise Error(f"{url}: {e}") from e
            time.sleep(5 * (attempt + 1))
    if len(data) != size or sha256(data) != digest:
        raise Error(f"{url} does not match its size and SHA-256")
    return data


def cmd_verify(args):
    entry = json.loads(Path(args.entry).read_text(encoding="utf-8"))
    for key in ASSETS:
        f = entry["versions"][0][key]
        download(f["url"], f["size"], f["sha256"])
        print(f"ok {key} {f['url']}")


def cmd_merge(args):
    entry = json.loads(Path(args.entry).read_text(encoding="utf-8"))
    index = read_index()
    new = entry["versions"][0]
    template = next((t for t in index["templates"] if t["id"] == entry["id"]), None)
    if template is None:
        template = {"versions": []}
        index["templates"].append(template)
    if any(v["version"] == new["version"] for v in template["versions"]):
        raise Error(f"{entry['id']} {new['version']} is already in templates.json")
    versions = sorted([*template["versions"], new], key=lambda v: version_key(v["version"]), reverse=True)
    # The template's details follow its latest release; versions keep their own.
    latest = versions[0]["version"] == new["version"]
    details = {k: (entry if latest else template).get(k) for k in DETAILS}
    template.clear()
    template["id"] = entry["id"]
    template.update({k: v for k, v in details.items() if v})
    template["latest"] = versions[0]["version"]
    template["versions"] = versions
    index["templates"].sort(key=lambda t: t["id"])
    write_index(index)
    print(f"added {entry['id']} {new['version']} to templates.json")
    return entry


def set_verified(v, verified):
    """Marks version v of the index verified (or no longer), "verified" before its files as
    the release writes them last."""
    marked = {k: x for k, x in v.items() if k != "verified" and k not in ASSETS}
    if verified:
        marked["verified"] = True
    marked.update({k: v[k] for k in ASSETS if k in v})
    v.clear()
    v.update(marked)


def cmd_sync_details(args):
    """Copies into templates.json the details of each template at its latest released version
    (template.json's name, vendor, model and description), and marks that version verified
    when template.json says so (a mark there is never removed: make mark-verified UNDO=1
    does). Those change without a new version."""
    index = read_index()
    synced = []
    verified = []
    for entry in index["templates"]:
        folder = TEMPLATES / entry.get("id", "")
        if not entry.get("id") or not (folder / CONFIG).is_file():
            continue
        t = read_template(folder)
        if t["version"] != entry.get("latest"):
            continue
        config = t["config"]
        details = {k: config[k] for k in DETAILS if config.get(k)}
        version = next((v for v in entry["versions"] if v.get("version") == t["version"]), None)
        verify = config.get("verified") is True and version is not None and version.get("verified") is not True
        if all(entry.get(k) == details.get(k) for k in DETAILS) and not verify:
            continue
        rest = {k: v for k, v in entry.items() if k not in ("id", *DETAILS)}
        entry.clear()
        entry["id"] = t["id"]
        entry.update(details)
        entry.update(rest)
        if verify:
            set_verified(version, True)
            verified.append(f"{t['id']} {t['version']}")
        synced.append(t["id"])
    if not synced:
        print("templates.json: nothing to update")
        return
    write_index(index)
    print(f"templates.json: {', '.join(synced)} updated")
    # Said apart: a mark that make mark-verified UNDO=1 removed comes back if template.json
    # still says verified.
    for which in verified:
        print(f"{which}: marked verified, as template.json says")


def cmd_mark_verified(args):
    """Marks a released version of a template verified in templates.json ("verified": true:
    printed and checked on the controller, it fits), the latest unless args.version says
    which; args.undo removes the mark. For a version found to fit after its release: a
    release copies template.json's "verified" otherwise."""
    index = read_index()
    template = next((t for t in index["templates"] if t.get("id") == args.template), None)
    version = args.version or (template or {}).get("latest")
    v = next((v for v in (template or {}).get("versions", []) if v.get("version") == version), None)
    if v is None:
        which = f"{args.template} {version}" if version else args.template
        raise Error(f"{which} is not in templates.json: only a released version can be verified")
    set_verified(v, not args.undo)
    write_index(index)
    print(f"{args.template} {version}: {'no longer verified' if args.undo else 'verified'} in templates.json")
    if args.undo and still_verified(args.template, version):
        print(
            f'{args.template}/{CONFIG} still says "verified": true: '
            "set it to false, or make sync-details marks it again"
        )


def still_verified(template_id, version):
    """Whether templates/<id>/template.json is at version and says "verified": true."""
    try:
        config = json.loads((TEMPLATES / template_id / CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(config, dict) and config.get("version") == version and config.get("verified") is True


def run(*cmd, capture=False, check=True):
    """Runs a command (git, gh) in the repository; its output, stripped, when capture."""
    try:
        r = subprocess.run(list(cmd), cwd=ROOT, check=check, text=True, capture_output=capture)
    except subprocess.CalledProcessError as e:
        raise Error(f"{' '.join(cmd[:3])} failed (exit {e.returncode}): {(e.stderr or '').strip()}") from e
    return (r.stdout or "").strip() if capture else ""


def release_draft(tag):
    """Whether the GitHub Release of tag is a draft: True, False when published, None when
    there is none."""
    answer = run("gh", "release", "view", tag, "--json", "isDraft", "--jq", ".isDraft", capture=True, check=False)
    return {"true": True, "false": False}.get(answer)


def cmd_unpublished(args):
    if release_draft(args.tag) is False:
        raise Error(f"Release {args.tag} is already published; release a new version instead.")


def cmd_publish(args):
    """Files go on a draft, published once they are all there: with release immutability on,
    a published release takes no more files."""
    if release_draft(args.tag):
        run("gh", "release", "delete", args.tag, "--yes")  # a draft left by a failed run; the tag stays
    run("gh", "release", "create", args.tag, "--draft", "--verify-tag", "--latest=false",
        "--title", args.title, "--notes-file", args.notes)  # fmt: skip
    run("gh", "release", "upload", args.tag, *args.files)
    run("gh", "release", "edit", args.tag, "--draft=false", "--latest=false")
    print(f"published {args.tag} with {len(args.files)} file(s)")


def pr_body(tag, repo, entry):
    """The description of a release's index pull request: a link to it and its entry."""
    url = f"https://github.com/{repo}/releases/tag/{tag}"
    text = json.dumps(entry, indent=2, ensure_ascii=False)
    return f"Adds release [{tag}]({url}) to templates.json.\n\n```json\n{text}\n```\n"


def cmd_pull_request(args):
    """The entry merged into templates.json and validated on the branch args.branch, made from
    the checked-out default branch, force-pushed (a re-run replaces what an earlier one left),
    and a pull request to args.base, unless one is open for that branch already."""
    run("git", "config", "user.name", "github-actions[bot]")
    run("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    run("git", "switch", "-c", args.branch)
    entry = cmd_merge(argparse.Namespace(entry=args.entry))
    cmd_validate(argparse.Namespace())
    run("git", "commit", "-am", f"Index {args.tag}")
    run("git", "push", "--force", "origin", f"HEAD:refs/heads/{args.branch}")
    opened = run("gh", "pr", "list", "--head", args.branch, "--state", "open",
                 "--json", "number", "--jq", ".[].number", capture=True)  # fmt: skip
    if opened:
        print(f"A pull request for {args.branch} is already open (#{opened}); its branch was updated.")
        return
    run("gh", "pr", "create", "--base", args.base, "--head", args.branch,
        "--title", f"Index {args.tag}", "--body", pr_body(args.tag, args.repo, entry))  # fmt: skip


# Marks the comments of ping-authors, which mention each author once per pull request.
AUTHORS_MARKER = "<!-- template-authors -->"
LOGIN_RE = re.compile(r"@([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)")


def changed_template_ids(paths):
    """The ids of the templates that paths (templates/<id>/...) are in, sorted."""
    ids = set()
    for path in paths:
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "templates" and ID_RE.match(parts[1]):
            ids.add(parts[1])
    return sorted(ids)


def first_author(repo, base, template_id):
    """The GitHub login of whoever made the first commit of templates/<id> on the branch
    base: its author. None for a template base doesn't have yet, or a commit that isn't
    linked to a GitHub account."""
    path = f"repos/{repo}/commits?sha={base}&path=templates/{template_id}&per_page=100"
    # "-" for a commit with no account (never a login): run strips the output, which would drop
    # empty lines at its end, the first commits'.
    logins = run("gh", "api", "--paginate", path, "--jq", '.[] | .author.login // "-"', capture=True).split()
    # Newest first: the last one is the first commit.
    return logins[-1] if logins and logins[-1] != "-" else None


def authors_to_ping(changed, author_of, pr_author, skip=(), already=()):
    """{login: [template ids]}: the authors of the changed templates (author_of(id) gives
    one, or None) to ask for a review, leaving out the pull request's author, the logins in
    skip (the maintainer, who reviews every pull request), bots, and those in already."""
    left_out = {x.lower() for x in (pr_author, *skip, *already)}
    pings: dict[str, list[str]] = {}
    for template_id in changed:
        login = author_of(template_id)
        if login and login.lower() not in left_out and not login.endswith("[bot]"):
            pings.setdefault(login, []).append(template_id)
    return pings


def authors_comment(pings):
    lines = [AUTHORS_MARKER]
    for login, ids in pings.items():
        names = ", ".join(f"`{i}`" for i in ids)
        lines.append(
            f"@{login}: this pull request changes {names}, which you submitted. Could you review "
            "it? The maintainer waits a week for your answer before deciding."
        )
    return "\n\n".join(lines) + "\n"


def cmd_ping_authors(args):
    """Runs from the base branch, with write access to the pull request: it reads the pull
    request's files and comments through the API only, never its code."""
    files = run("gh", "api", "--paginate", f"repos/{args.repo}/pulls/{args.pr}/files?per_page=100",
                "--jq", ".[] | .filename, (.previous_filename // empty)", capture=True).splitlines()  # fmt: skip
    changed = changed_template_ids(files)
    # Only this workflow's own comments count: anyone could write the marker.
    earlier = run("gh", "api", "--paginate", f"repos/{args.repo}/issues/{args.pr}/comments?per_page=100",
                  "--jq", '.[] | select(.user.login == "github-actions[bot]") | .body', capture=True)  # fmt: skip
    already = LOGIN_RE.findall(earlier) if AUTHORS_MARKER in earlier else []
    pings = authors_to_ping(
        changed, lambda i: first_author(args.repo, args.base, i), args.author, args.skip or (), already
    )
    if not pings:
        print(f"no author to ask (templates changed: {', '.join(changed) or 'none'})")
        return
    run("gh", "pr", "comment", str(args.pr), "--repo", args.repo, "--body", authors_comment(pings))
    print(f"asked {', '.join(pings)}")


def without_details(config):
    """template.json's settings that make the template what it is: all but its details and
    whether it is verified, which change without a new version."""
    if not isinstance(config, dict):
        return config
    return {k: v for k, v in config.items() if k not in (*DETAILS, "verified")}


def same_json(value):
    return json.dumps(value, sort_keys=True)


def changed_since_release(template_id, version):
    """Whether templates/<id> differs from its release <id>-<version> (its tag), the
    working tree and its untracked files included; None when the tag isn't there to compare
    with (a clone without tags). Only what makes the template counts: its drawing, its
    reference and template.json's settings, not its details (name, vendor, model,
    description), whether it is verified, or its README.md."""
    tag = f"{template_id}-{version}"
    found = subprocess.run(["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"],
                           cwd=ROOT, capture_output=True, check=False)  # fmt: skip
    if found.returncode != 0:
        return None
    path = f"templates/{template_id}"
    pathspec = ["--", path, f":(exclude){path}/{THUMBNAIL}", f":(exclude){path}/{README}"]
    diff = subprocess.run(["git", "diff", "--name-only", tag, *pathspec], cwd=ROOT, capture_output=True, check=False)
    if diff.returncode != 0:
        raise Error(f"git diff {tag} failed (exit {diff.returncode}): {diff.stderr.decode(errors='replace').strip()}")
    for changed in diff.stdout.decode(errors="replace").splitlines():
        if changed != f"{path}/{CONFIG}":
            return True
        released = subprocess.run(["git", "show", f"{tag}:{changed}"], cwd=ROOT, capture_output=True, check=False)
        try:
            before = json.loads(released.stdout) if released.returncode == 0 else None
            now = json.loads((ROOT / changed).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True
        # As JSON text: Python's == takes 1, 1.0 and true for the same value.
        if before is None or same_json(without_details(before)) != same_json(without_details(now)):
            return True
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", *pathspec],
                               cwd=ROOT, capture_output=True, check=False)  # fmt: skip
    if untracked.returncode != 0:
        raise Error(f"git ls-files failed (exit {untracked.returncode})")
    return bool(untracked.stdout.strip())


def asset_errors(where, tag, f):
    if not isinstance(f, dict):
        return [f"{where} is missing"]
    errors = []
    url = f.get("url", "")
    if not isinstance(url, str) or not re.fullmatch(
        r"https://github\.com/[^/]+/[^/]+/releases/download/" + re.escape(tag) + r"/[^/]+", url
    ):
        errors.append(f"{where}: url is not a release asset of {tag}")
    if not isinstance(f.get("sha256"), str) or not SHA256_RE.match(f["sha256"]):
        errors.append(f"{where}: bad sha256")
    if not isinstance(f.get("size"), int) or isinstance(f.get("size"), bool) or f["size"] <= 0:
        errors.append(f"{where}: bad size")
    return errors


def index_errors(index):
    """Problems with templates.json on its own."""
    if index.get("format") != 1 or not isinstance(index.get("templates"), list):
        return ["templates.json: needs format 1 and a templates list"]
    errors = []
    ids = set()
    for t in index["templates"]:
        tid = t.get("id")
        if not isinstance(tid, str) or not ID_RE.match(tid):
            errors.append(f"templates.json: id {tid!r} is not an id")
        elif tid in ids:
            errors.append(f"templates.json: {tid} listed twice")
        ids.add(tid)
        if not is_text(t.get("name")):
            errors.append(f"templates.json: {tid} has no name")
        versions = t.get("versions")
        if not isinstance(versions, list) or not versions:
            errors.append(f"templates.json: {tid} has no versions")
            continue
        seen = set()
        for v in versions:
            version = v.get("version")
            where = f"templates.json: {tid} {version}"
            if not isinstance(version, str) or not VERSION_RE.match(version):
                errors.append(f"{where}: version is not x.y")
                continue
            if version in seen:
                errors.append(f"{where} listed twice")
            seen.add(version)
            if not isinstance(v.get("released"), str) or not DATE_RE.match(v["released"]):
                errors.append(f"{where}: released is not YYYY-MM-DD")
            errors += engines_errors(f"{where}: engines", v)
            if "verified" in v and not isinstance(v["verified"], bool):
                errors.append(f"{where}: verified must be true or false")
            for key in ASSETS:
                errors += asset_errors(f"{where} {key}", f"{tid}-{version}", v.get(key))
        if seen and t.get("latest") != max(seen, key=version_key):
            newest = max(seen, key=version_key)
            errors.append(f"templates.json: {tid}: latest is {t.get('latest')!r}, its latest version is {newest}")
    return errors


def folder_errors(t, entry):
    """Where the template t disagrees with its entry in the index: its details are copied
    there by each release, so a released version must keep them, and its files too."""
    latest = entry.get("latest")
    if not isinstance(latest, str) or not VERSION_RE.match(latest):
        return []
    tid, version = t["id"], t["version"]
    if version_key(version) < version_key(latest):
        return [f"{tid}: {CONFIG} has version {version}, older than the latest release {latest}"]
    if version != latest:
        return []
    errors = [
        f"{tid}: {CONFIG} {k} {t['config'].get(k)!r} differs from templates.json's {entry.get(k)!r}: "
        "copy it there with make sync-details"
        for k in DETAILS
        if t["config"].get(k) != entry.get(k)
    ]
    changed = changed_since_release(tid, version)
    if changed is None:
        print(f"::warning::{tid}: no tag {tid}-{version} here, so its files weren't compared with its release "
              "(git fetch --tags)")  # fmt: skip
    elif changed:
        errors.append(f"{tid}: changed since its release {tid}-{version}: raise its version in {CONFIG}")
    return errors


def cmd_validate(args):
    errors = []
    templates = {}
    for folder in template_dirs():
        try:
            t = read_template(folder)
            templates[t["id"]] = t
        except Error as e:
            errors.append(str(e))
    if TEMPLATES.is_dir():
        errors += [f"templates/{p.name}: not a folder" for p in TEMPLATES.iterdir() if p.is_file()]
    index = read_index()
    errors += index_errors(index)
    for entry in index.get("templates", []) if isinstance(index.get("templates"), list) else []:
        if entry.get("id") in templates:
            errors += folder_errors(templates[entry["id"]], entry)
    for problem in errors:
        print(f"::error::{problem}")
    if errors:
        raise Error(f"{len(errors)} problem(s)")
    print(f"ok: {len(templates)} templates, {len(index['templates'])} in the index")


def cmd_version(args):
    print(read_template(TEMPLATES / args.template)["version"])


def thumbnail_path(template_id, version):
    """Where the site serves a version's thumbnail (site/index.js looks for it there). The id
    and version come from the index: checked here, so the path stays inside thumbnails/."""
    if not ID_RE.match(template_id) or not VERSION_RE.match(version):
        raise Error(f"{template_id!r} {version!r}: not a template id and version")
    return Path("thumbnails") / f"{template_id}-{version}.jpg"


def cmd_site_assets(args):
    out = Path(args.out)
    count = 0
    for t in read_index()["templates"]:
        for v in t["versions"]:
            f = v["thumbnail"]
            path = out / thumbnail_path(t["id"], v["version"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(download(f["url"], f["size"], f["sha256"]))
            count += 1
    print(f"{count} thumbnail(s) in {out / 'thumbnails'}")


def cmd_preview(args):
    """The site with an index of the working tree's templates, each at its folder's version,
    files next to it: what the page will show once they are released."""
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE, out)
    released = {t["id"]: t for t in read_index()["templates"]}
    templates = []
    for folder in template_dirs():
        strays: list[str] = []
        try:
            t = read_template(folder, strays)
            files = release_files(t)
        except Error as e:
            print(f"skipped {e}", file=sys.stderr)
            continue
        if strays:
            # Left out of its zip; make validate refuses them.
            print(f"{t['id']}: ignored {', '.join(strays)}: not a file of a template", file=sys.stderr)
        refs = {}
        for key, name, path in (
            ("thumbnail", THUMBNAIL, thumbnail_path(t["id"], t["version"])),
            ("file", f"{t['id']}.zip", Path("files") / f"{t['id']}-{t['version']}.zip"),
        ):
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            (out / path).write_bytes(files[name])
            refs[key] = {"url": path.as_posix(), "sha256": sha256(files[name]), "size": len(files[name])}
        old = next((v for v in released.get(t["id"], {}).get("versions", []) if v["version"] == t["version"]), None)
        changes = old.get("changes") if old else "Not released yet"
        templates.append(template_entry(t, refs, changes, old["released"] if old else None))
    index = {"format": 1, "name": read_index().get("name", "Templates") + " (preview)", "templates": templates}
    (out / "templates.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"preview of {len(templates)} template(s) in {out}")


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    """Serves files as http.server does, each with Cache-Control: no-store: browsers would
    otherwise keep an older index.js after make serve builds the page again."""

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def cmd_serve(args):
    handler = functools.partial(NoCacheHandler, directory=str(args.dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"Browse http://127.0.0.1:{args.port}/ (Ctrl+C to stop)")
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("resolve")
    s.add_argument("tag")
    s.set_defaults(fn=cmd_resolve)
    s = sub.add_parser("build")
    s.add_argument("tag")
    s.add_argument("--out", required=True, help="folder to write the release's files in")
    s.set_defaults(fn=cmd_build)
    s = sub.add_parser("prepare")
    s.add_argument("tag")
    s.add_argument("--assets", required=True, help="folder with the release's files (build)")
    s.add_argument("--base-url", required=True, help="URL the files are published under")
    s.add_argument("--out", required=True, help="index entry to write")
    s.add_argument("--notes", help="release notes to write")
    s.set_defaults(fn=cmd_prepare)
    s = sub.add_parser("verify")
    s.add_argument("entry")
    s.set_defaults(fn=cmd_verify)
    s = sub.add_parser("unpublished")
    s.add_argument("tag")
    s.set_defaults(fn=cmd_unpublished)
    s = sub.add_parser("publish")
    s.add_argument("tag")
    s.add_argument("--notes", required=True, help="release notes (from prepare)")
    s.add_argument("--title", required=True, help="the release's title")
    s.add_argument("files", nargs="+", help="the files to publish")
    s.set_defaults(fn=cmd_publish)
    s = sub.add_parser("merge")
    s.add_argument("entry")
    s.set_defaults(fn=cmd_merge)
    s = sub.add_parser("pull-request")
    s.add_argument("tag")
    s.add_argument("entry")
    s.add_argument("--base", required=True, help="the branch to merge into (the default branch)")
    s.add_argument("--branch", required=True, help="the branch to commit on, made from the checked-out one")
    s.add_argument("--repo", required=True, help="OWNER/REPO, for the release's link")
    s.set_defaults(fn=cmd_pull_request)
    s = sub.add_parser("mark-verified")
    s.add_argument("template")
    s.add_argument("--version", help="the version printed and checked (the latest if not given)")
    s.add_argument("--undo", action="store_true", help="remove the mark")
    s.set_defaults(fn=cmd_mark_verified)
    s = sub.add_parser("sync-details")
    s.set_defaults(fn=cmd_sync_details)
    s = sub.add_parser("ping-authors")
    s.add_argument("--repo", required=True, help="OWNER/REPO")
    s.add_argument("--pr", required=True, type=int, help="the pull request's number")
    s.add_argument("--base", required=True, help="the branch it merges into")
    s.add_argument("--author", required=True, help="its author's login")
    s.add_argument("--skip", nargs="*", help="logins never to ask (the maintainer)")
    s.set_defaults(fn=cmd_ping_authors)
    s = sub.add_parser("validate")
    s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("version")
    s.add_argument("template")
    s.set_defaults(fn=cmd_version)
    s = sub.add_parser("site-assets")
    s.add_argument("out")
    s.set_defaults(fn=cmd_site_assets)
    s = sub.add_parser("preview")
    s.add_argument("out")
    s.set_defaults(fn=cmd_preview)
    s = sub.add_parser("serve")
    s.add_argument("dir")
    s.add_argument("--port", type=int, default=8766)
    s.set_defaults(fn=cmd_serve)
    args = ap.parse_args()
    try:
        args.fn(args)
    except Error as e:
        print(f"::error::{e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
