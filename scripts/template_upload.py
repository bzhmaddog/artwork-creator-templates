#!/usr/bin/env python3
"""Writes a template pushed by the app (a zip, as the app exports one) into templates/<id>/.

Only the template's own files are written: template.json, template.svg and the reference
template.json names. Everything else the zip holds (thumbnail.jpg, imported.json, ...) is
reported as ignored. When the template exists, its folder is replaced: files that aren't
the template's (README.md) are kept, a reference no longer named is removed, uncommitted changes
are overwritten, and the name in template.json stays the repository's. The folder is built beside
the old one, checked, then swapped in, so a failure leaves it as it was.

Standard library only (Python 3.11+).
"""

import io
import json
import shutil
import stat
import xml.etree.ElementTree as ET
import zipfile
from pathlib import PurePosixPath

import template_index
from template_index import CONFIG, DRAWING, Error

MAX_UPLOAD = 256 * 1024 * 1024
# Files a push never writes, even named as the reference: what a template folder keeps of
# its own (thumbnail.jpg, README.md) and the app's records of an installed template.
NEVER_WRITTEN = (template_index.THUMBNAIL, template_index.README, "imported.json", "source.json")


def _entries(z):
    """The files of the zip as (parts, ZipInfo), checked: an entry that is absolute, climbs out
    with .. or is a symlink refuses the whole zip. Folders, hidden files and macOS's
    __MACOSX are left out."""
    entries = []
    total = 0
    for info in z.infolist():
        name = info.filename
        parts = PurePosixPath(name.replace("\\", "/")).parts
        drive = bool(parts) and len(parts[0]) == 2 and parts[0][1] == ":"
        if name.startswith(("/", "\\")) or ".." in parts or drive:
            raise Error(f"unsafe path in the zip: {name!r}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise Error(f"symlinks are not allowed in a template: {name!r}")
        total += info.file_size
        if total > MAX_UPLOAD:
            raise Error("the zip is too big")
        if info.is_dir() or not parts or any(p.startswith(".") or p == "__MACOSX" for p in parts):
            continue
        entries.append((parts, info))
    return entries


def _base(entries):
    """The folder of the zip holding template.json: the top level or the single top folder."""
    bases = {parts[:-1] for parts, _ in entries if parts[-1] == CONFIG and len(parts) <= 2}
    if not bases:
        raise Error(f"the zip has no {CONFIG}")
    if len(bases) > 1:
        raise Error(f"the zip holds several templates ({CONFIG} in more than one folder)")
    return bases.pop()


def _reference(config):
    """The file name config's reference names, when a push may write it."""
    name = template_index.reference_name(config)
    return None if name in NEVER_WRITTEN else name


def _read_pushed(data):
    """The pushed template as ({name: bytes} of the files to write, config, ignored names)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise Error(f"not a zip: {e}") from e
    with z:
        entries = _entries(z)
        base = _base(entries)
        files = {}
        ignored = []
        for parts, info in entries:
            inside = parts[: len(base)] == base and len(parts) == len(base) + 1
            if inside:
                files[parts[-1]] = info
            else:
                ignored.append("/".join(parts))
        if DRAWING not in files:
            raise Error(f"the zip has no {DRAWING}")
        try:
            config = json.loads(z.read(files[CONFIG]).decode("utf-8"))
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            raise Error(f"can't read {CONFIG}: {e}") from e
        if not isinstance(config, dict):
            raise Error(f"{CONFIG} is not an object")
        keep = {CONFIG, DRAWING}
        reference = _reference(config)
        if reference in files:
            keep.add(reference)
        ignored += sorted(n for n in files if n not in keep)
        try:
            contents = {n: z.read(files[n]) for n in sorted(keep)}
            ET.fromstring(contents[DRAWING])
        except (ET.ParseError, OSError, zipfile.BadZipFile) as e:
            raise Error(f"can't read {DRAWING}: {e}") from e
    return contents, config, ignored


def _existing_config(folder):
    try:
        config = json.loads((folder / CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return config if isinstance(config, dict) else None


def _build(folder, staged, contents, config):
    """The new folder in staged: what folder has that isn't the template's own, then the pushed
    files. The old reference stays when config still names it and the zip doesn't hold it."""
    staged.mkdir()
    old = _existing_config(folder) if folder.is_dir() else None
    replaced = {CONFIG, DRAWING, *contents}
    old_reference = _reference(old) if old else None
    if old_reference != _reference(config):
        replaced.add(old_reference)
    if folder.is_dir():
        for p in folder.iterdir():
            if p.name in replaced:
                continue
            if p.is_dir() and not p.is_symlink():
                shutil.copytree(p, staged / p.name, symlinks=True)
            else:
                shutil.copy2(p, staged / p.name, follow_symlinks=False)
    if old and isinstance(old.get("name"), str):
        config["name"] = old["name"]
    contents[CONFIG] = (json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    for name, data in contents.items():
        (staged / name).write_bytes(data)


def _swap(folder, staged, backup):
    """Puts staged in place of folder; the old one is restored if that fails."""
    had = folder.exists()
    try:
        if had:
            folder.replace(backup)
        staged.replace(folder)
    except OSError as e:
        if had and backup.exists() and not folder.exists():
            backup.replace(folder)
        raise Error(f"can't write {folder.name}: {e}") from e
    if had:
        shutil.rmtree(backup, ignore_errors=True)


def _index_problems(t, warnings):
    """What make validate will say of t and its entry in the index."""
    try:
        entries = template_index.read_index()["templates"]
        entry = next((e for e in entries if e.get("id") == t["id"]), None)
        return template_index.entry_errors(t, entry) if entry else []
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
        warnings.append(f"{t['id']}: can't compare with templates.json: {e}")
        return []


def _release_warnings(template_id, version):
    """Whether the template written, at version, differs from its release, as warnings."""
    try:
        changed = template_index.changed_since_release(template_id, version)
        untagged = changed is None and version in template_index.released_versions(template_id)
    except (Error, OSError, ValueError, LookupError, TypeError, AttributeError) as e:
        return [f"{template_id}: can't compare with its release: {e}"]
    if untagged:
        return [f"{template_id} {version} is released but its tag isn't here to compare with (git fetch --tags)"]
    if changed:
        return [f"{template_id} {version} is released and its files changed: raise its version"]
    return []


def write_upload(template_id, data):
    """Writes the zip data as templates/<template_id>/ and returns {"id", "created", "problems"
    (what template_index finds wrong with it), "warnings", "ignored"}. Raises
    template_index.Error for a refused upload; nothing is written then."""
    if not isinstance(template_id, str) or not template_index.ID_RE.match(template_id):
        raise Error(f"{template_id!r} is not a template id: lowercase letters, digits and single hyphens")
    if len(data) > MAX_UPLOAD:
        raise Error("the zip is too big")
    contents, config, ignored = _read_pushed(data)
    templates = template_index.TEMPLATES
    folder = templates / template_id
    staged = templates / f".{template_id}.upload"
    backup = templates / f".{template_id}.replaced"
    problems: list[str] = []
    warnings: list[str] = []
    try:
        templates.mkdir(exist_ok=True)
        if backup.exists() and not folder.exists():
            # A push stopped in the middle of its swap: the backup is the only copy.
            backup.replace(folder)
        created = not folder.exists()
        for leftover in (staged, backup):
            shutil.rmtree(leftover, ignore_errors=True)
        _build(folder, staged, contents, config)
        # Checked before the swap: a template that can't be read (a symlink kept) replaces nothing.
        t = template_index.read_template(staged, problems=problems, template_id=template_id)
        problems += _index_problems(t, warnings)
        _swap(folder, staged, backup)
    except OSError as e:
        raise Error(f"can't write {template_id}: {e}") from e
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    warnings += _release_warnings(template_id, t["version"])
    return {"id": template_id, "created": created, "problems": problems, "warnings": warnings, "ignored": ignored}
