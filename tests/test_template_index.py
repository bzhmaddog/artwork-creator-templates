"""Tests of scripts/template_index.py: the checks of the templates and of templates.json, and
the release commands, on throwaway repositories (tests/repo.py)."""

import argparse
import contextlib
import functools
import hashlib
import http.client
import http.server
import io
import json
import pathlib
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest import mock

import template_upload

import template_index
from tests.repo import SVG, RepoTestCase, config, index_entry, release_version

FAKE_JPEG = b"\xff\xd8 a thumbnail \xff\xd9"


ASSET_URL = "https://github.com/o/r/releases/download/acme-pad-1.0/t.jpg"


def args(**kw):
    return argparse.Namespace(**kw)


def quiet(fn, *a):
    """fn(*a), its output (stdout and stderr) captured and returned with its result."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        result = fn(*a)
    return result, out.getvalue()


class ReadTemplateTest(RepoTestCase):
    def test_a_valid_template_lists_its_files(self):
        t = template_index.read_template(self.add_template())
        self.assertEqual(t["id"], "acme-pad")
        self.assertEqual(t["version"], "1.0")
        self.assertEqual(t["files"], ["template.json", "template.svg"])

    def test_the_reference_is_one_of_its_files(self):
        folder = self.add_template(reference={"file": "ref.png", "center": [0, 0], "size": [1, 1]})
        (folder / "ref.png").write_bytes(b"png")
        self.assertIn("ref.png", template_index.read_template(folder)["files"])

    def test_a_readme_thumbnail_and_hidden_files_are_allowed(self):
        folder = self.add_template()
        for name in ("README.md", "thumbnail.jpg", ".DS_Store"):
            (folder / name).write_text("x")
        self.assertEqual(template_index.read_template(folder)["files"], ["template.json", "template.svg"])

    def assert_problem(self, folder, text):
        with self.assertRaises(template_index.Error) as caught:
            template_index.read_template(folder)
        self.assertIn(text, str(caught.exception))

    def test_folder_names_are_ids(self):
        self.assert_problem(self.add_template("Acme Pad"), "folder name is not an id")

    def test_versions_are_x_y(self):
        self.assert_problem(self.add_template(version="1.0.0"), "is not x.y")
        self.assert_problem(self.add_template("other", version=None), "version is missing")

    def test_name_and_page_are_needed(self):
        self.assert_problem(self.add_template(name=" "), "name is missing")
        self.assert_problem(self.add_template("b", page=None), "page is missing")
        self.assert_problem(self.add_template("c", page={"size": "A9", "orientation": "landscape"}), "page size")
        self.assert_problem(self.add_template("d", page={"size": "A4"}), "page orientation")

    def test_a_custom_page_is_a_size_in_mm(self):
        folder = self.add_template(page={"size": [250, 400], "orientation": "portrait"})
        template_index.read_template(folder)
        self.assert_problem(self.add_template("e", page={"size": [250, 0], "orientation": "portrait"}), "page size")

    def test_the_description_is_one_line(self):
        self.assert_problem(self.add_template(description="a\nb"), "one line")

    def test_elements_name_groups_of_the_svg(self):
        elements = [{"kind": "outline", "id": "outline"}, {"kind": "holes", "id": "nowhere"}]
        self.assert_problem(self.add_template(elements=elements), "no group with id 'nowhere'")

    def test_problems_can_be_collected_rather_than_raised(self):
        problems: list[str] = []
        t = template_index.read_template(self.add_template(version=None), problems=problems)
        self.assertEqual(problems, ["version is missing"])
        self.assertEqual(t["version"], "0.0")

    def test_one_outline_exactly(self):
        two = [{"kind": "outline", "id": "outline"}, {"kind": "outline", "id": "buttons"}]
        self.assert_problem(self.add_template(elements=two), "exactly one outline element, has 2")
        none = [{"kind": "holes", "id": "buttons"}]
        self.assert_problem(self.add_template("b", elements=none), "has 0")

    def test_element_kinds_ids_and_colors(self):
        elements = [
            {"kind": "outline", "id": "outline", "color": "red"},
            {"kind": "anchors", "id": "buttons"},
            {"kind": "holes", "id": "buttons"},
        ]
        folder = self.add_template(elements=elements)
        self.assert_problem(folder, "is not #rrggbb")
        self.assert_problem(folder, "kind 'anchors'")
        self.assert_problem(folder, "used twice")

    def test_optional_holes(self):
        fine = [
            {"kind": "outline", "id": "outline"},
            {"kind": "holes", "id": "buttons", "optional": True, "off_by_default": True},
        ]
        template_index.read_template(self.add_template(elements=fine))
        wrong = [
            {"kind": "outline", "id": "outline", "optional": True},
            {"kind": "holes", "id": "buttons", "optional": "yes", "off_by_default": True},
        ]
        folder = self.add_template("b", elements=wrong)
        self.assert_problem(folder, "only holes can be optional")
        self.assert_problem(folder, "optional must be true or false")
        self.assert_problem(folder, "off_by_default needs optional")

    def test_other_files_are_refused(self):
        folder = self.add_template()
        (folder / "notes.txt").write_text("x")
        self.assert_problem(folder, "notes.txt: not a file of a template")

    def test_a_missing_reference_is_refused(self):
        self.assert_problem(self.add_template(reference={"file": "ref.png"}), "is not in the folder")
        self.assert_problem(self.add_template("b", reference={"file": "../ref.png"}), "reference.file must be")

    def test_the_reference_cant_be_one_of_the_templates_own_files(self):
        for i, name in enumerate(("template.json", "template.svg", "thumbnail.jpg", "README.md")):
            folder = self.add_template(f"t{i}", reference={"file": name})
            if not (folder / name).exists():
                (folder / name).write_text("x")
            self.assert_problem(folder, "one of the template's own files")

    def test_name_and_vendor_are_one_line(self):
        self.assert_problem(self.add_template(name="Pad\nid=other"), "name must be one line")
        self.assert_problem(self.add_template("b", vendor="Acme\r"), "vendor must be one line")
        self.assert_problem(self.add_template("c", model="Pad\n2"), "model must be one line")
        self.assert_problem(self.add_template("d", model=" "), "model must be a non-empty string")

    def test_a_custom_page_size_within_the_apps_range(self):
        template_index.read_template(self.add_template(page={"size": [20, 1500], "orientation": "portrait"}))
        for i, size in enumerate(([19, 100], [100, 1501])):
            folder = self.add_template(f"t{i}", page={"size": size, "orientation": "portrait"})
            self.assert_problem(folder, "must be 20 to 1500 mm")

    def test_symlinks_are_refused(self):
        outside = self.root / "secret.png"
        outside.write_bytes(b"x")
        folder = self.add_template(reference={"file": "ref.png"})
        (folder / "ref.png").symlink_to(outside)
        self.assert_problem(folder, "symlinks are not allowed in a template: ref.png")
        folder = self.add_template("b", svg=None)
        (folder / "template.svg").symlink_to(self.add_template("c") / "template.svg")
        self.assert_problem(folder, "symlinks are not allowed in a template: template.svg")
        folder = self.add_template("d")
        (folder / ".hidden").symlink_to(outside)
        self.assert_problem(folder, "symlinks are not allowed in a template: .hidden")
        linked = self.root / "templates" / "e"
        linked.symlink_to(self.add_template("f"), target_is_directory=True)
        self.assert_problem(linked, "symlinks are not allowed in a template: e")

    def test_texts_map_languages_to_catalogs(self):
        folder = self.add_template(texts={"fr-FR": {"Buttons": "Boutons"}})
        template_index.read_template(folder)
        self.assert_problem(self.add_template("b", texts={"fr-FR": "Boutons"}), "texts must map")

    def test_engines_ask_for_an_app_version(self):
        for req in (">=0.24.0", "^1.2", "~1.2.3", "1.*", "*", ">=0.24, <0.30", "=1.0.0-beta.1"):
            template_index.read_template(self.add_template(engines={"app": req}))
        self.assert_problem(self.add_template("b", engines={"app": "0.24 or later"}), "not a version requirement")
        self.assert_problem(self.add_template("c", engines={"app": ""}), "not a version requirement")
        self.assert_problem(self.add_template("d", engines={"app": 25}), "not a version requirement")
        self.assert_problem(self.add_template("e", engines=">=0.24.0"), 'engines must be {"app"')
        self.assert_problem(self.add_template("f", engines={"app": "*", "sdk": "*"}), 'engines must be {"app"')

    def test_unreadable_files(self):
        self.assert_problem(self.add_template(svg=None), "can't read template.svg")
        folder = self.add_template("b")
        (folder / "template.json").write_text("{")
        self.assert_problem(folder, "can't read template.json")

    def test_verified_is_true_or_false(self):
        template_index.read_template(self.add_template(verified=True))
        template_index.read_template(self.add_template("b", verified=False))
        self.assert_problem(self.add_template("c", verified="yes"), "verified must be true or false")


class TagTest(RepoTestCase):
    def test_a_tag_names_a_folder_and_its_version(self):
        self.add_template()
        self.assertEqual(template_index.parse_tag("acme-pad-1.0")["id"], "acme-pad")

    def test_the_longest_folder_wins(self):
        self.add_template("pad")
        self.add_template("pad-2")
        self.assertEqual(template_index.parse_tag("pad-2-1.0")["id"], "pad-2")

    def test_the_version_must_be_the_folders(self):
        self.add_template()
        with self.assertRaisesRegex(template_index.Error, "says version 1.0"):
            template_index.parse_tag("acme-pad-1.1")

    def test_bad_tags(self):
        self.add_template()
        for tag in ("acme-pad-1.0.0", "acme-pad", "nothing-1.0"):
            with self.assertRaises(template_index.Error):
                template_index.parse_tag(tag)

    def test_resolve_prints_outputs_and_refuses_a_released_version(self):
        self.add_template()
        _, out = quiet(template_index.cmd_resolve, args(tag="acme-pad-1.0"))
        self.assertEqual(out.splitlines(), ["id=acme-pad", "version=1.0", "title=Acme - Pad 1.0"])
        self.write_index([index_entry()])
        with self.assertRaisesRegex(template_index.Error, "already in templates.json"):
            template_index.cmd_resolve(args(tag="acme-pad-1.0"))

    def test_version(self):
        self.add_template(version="2.3")
        _, out = quiet(template_index.cmd_version, args(template="acme-pad"))
        self.assertEqual(out.strip(), "2.3")


class BuildTest(RepoTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(template_index, "draw_thumbnail", return_value=FAKE_JPEG)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_zip_is_the_template_in_a_folder_with_its_thumbnail(self):
        folder = self.add_template()
        (folder / "README.md").write_text("notes")
        (folder / "thumbnail.jpg").write_bytes(b"made by hand")
        files = template_index.release_files(template_index.read_template(folder))
        self.assertEqual(sorted(files), ["acme-pad.zip", "thumbnail.jpg"])
        with zipfile.ZipFile(io.BytesIO(files["acme-pad.zip"])) as z:
            self.assertEqual(
                z.namelist(), ["acme-pad/template.json", "acme-pad/template.svg", "acme-pad/thumbnail.jpg"]
            )
            # The thumbnail drawn, never the one in the folder.
            self.assertEqual(z.read("acme-pad/thumbnail.jpg"), FAKE_JPEG)
            self.assertEqual(z.read("acme-pad/template.svg").decode(), SVG)
            self.assertEqual({i.date_time for i in z.infolist()}, {template_index.ZIP_DATE})

    def test_the_same_template_makes_the_same_zip(self):
        t = template_index.read_template(self.add_template())
        first = template_index.zip_bytes(t, FAKE_JPEG)
        second = template_index.zip_bytes(t, FAKE_JPEG)
        self.assertEqual(first, second)

    def test_build_then_prepare(self):
        self.add_template()
        out = self.root / "dist"
        quiet(template_index.cmd_build, args(tag="acme-pad-1.0", out=str(out)))
        base = "https://github.com/o/r/releases/download/acme-pad-1.0"
        entry_path, notes = self.root / "entry.json", self.root / "notes.md"
        with mock.patch.object(template_index, "tag_message", return_value="First release"):
            template_index.cmd_prepare(
                args(tag="acme-pad-1.0", assets=str(out), base_url=base + "/", out=str(entry_path), notes=str(notes))
            )
        entry = json.loads(entry_path.read_text())
        self.assertEqual(list(entry), ["id", "name", "vendor", "description", "latest", "versions"])
        v = entry["versions"][0]
        self.assertEqual(list(v), ["version", "released", "changes", "thumbnail", "file"])
        self.assertEqual(v["changes"], "First release")
        self.assertEqual(v["thumbnail"]["url"], base + "/thumbnail.jpg")
        zip_data = (out / "acme-pad.zip").read_bytes()
        self.assertEqual(
            v["file"],
            {"url": base + "/acme-pad.zip", "sha256": hashlib.sha256(zip_data).hexdigest(), "size": len(zip_data)},
        )
        self.assertIn("First release", notes.read_text())

    def test_prepare_needs_the_files(self):
        self.add_template()
        with self.assertRaisesRegex(template_index.Error, "missing from"):
            template_index.cmd_prepare(
                args(tag="acme-pad-1.0", assets=str(self.root), base_url="x", out="e", notes=None)
            )

    def test_a_template_without_vendor_or_description(self):
        t = template_index.read_template(self.add_template(vendor=None, description=None))
        entry = template_index.template_entry(t, {"thumbnail": {}, "file": {}})
        self.assertNotIn("vendor", entry)
        self.assertNotIn("model", entry)
        self.assertNotIn("description", entry)
        self.assertNotIn("engines", entry["versions"][0])

    def test_engines_go_into_the_version(self):
        t = template_index.read_template(self.add_template(engines={"app": ">=0.24.0"}))
        entry = template_index.template_entry(t, {"thumbnail": {}, "file": {}})
        self.assertEqual(entry["versions"][0]["engines"], {"app": ">=0.24.0"})

    def test_verified_goes_into_the_version_when_true(self):
        for verified, expected in ((True, True), (False, None), (None, None)):
            t = template_index.read_template(self.add_template(verified=verified))
            entry = template_index.template_entry(t, {"thumbnail": {}, "file": {}})
            self.assertEqual(entry["versions"][0].get("verified"), expected)


class MergeTest(RepoTestCase):
    def merge(self, entry):
        path = self.root / "entry.json"
        path.write_text(json.dumps(entry))
        quiet(template_index.cmd_merge, args(entry=str(path)))

    def test_a_first_release_adds_the_template(self):
        self.merge(index_entry())
        self.assertEqual(self.read_index()["templates"], [index_entry()])

    def test_versions_newest_first_details_of_the_latest(self):
        self.write_index([index_entry(versions=("1.0",))])
        self.merge(index_entry(versions=("1.10",), description="Better"))
        t = self.read_index()["templates"][0]
        self.assertEqual([v["version"] for v in t["versions"]], ["1.10", "1.0"])
        self.assertEqual(t["latest"], "1.10")
        self.assertEqual(t["description"], "Better")

    def test_an_older_version_keeps_the_details_of_the_latest(self):
        self.write_index([index_entry(versions=("2.0",))])
        self.merge(index_entry(versions=("1.5",), description="Older"))
        t = self.read_index()["templates"][0]
        self.assertEqual((t["latest"], t["description"]), ("2.0", "A test pad"))

    def test_templates_by_id(self):
        self.write_index([index_entry("zeta")])
        self.merge(index_entry("alpha"))
        self.assertEqual([t["id"] for t in self.read_index()["templates"]], ["alpha", "zeta"])

    def test_a_version_once(self):
        self.write_index([index_entry()])
        with self.assertRaisesRegex(template_index.Error, "already in templates.json"):
            self.merge(index_entry())

    def test_a_new_version_isnt_verified_and_the_others_stay_so(self):
        entry = index_entry(versions=("1.0",))
        entry["versions"][0]["verified"] = True
        self.write_index([entry])
        self.merge(index_entry(versions=("1.1",)))
        versions = self.read_index()["templates"][0]["versions"]
        self.assertEqual([v.get("verified") for v in versions], [None, True])


class SyncDetailsTest(RepoTestCase):
    def test_the_latest_versions_details_and_verified_go_into_the_index(self):
        self.add_template(description="Better words", vendor=None, verified=True)
        self.add_template("newer", version="2.0", description="Unreleased")
        self.write_index([index_entry(), index_entry("newer")])
        _, out = quiet(template_index.cmd_sync_details, args())
        self.assertIn("acme-pad updated", out)
        self.assertIn("acme-pad 1.0: marked verified", out)
        pad, newer = self.read_index()["templates"]
        self.assertEqual(list(pad), ["id", "name", "description", "latest", "versions"])
        self.assertEqual(pad["description"], "Better words")
        self.assertTrue(pad["versions"][0]["verified"])
        # Not released at its folder's version: left as it is.
        self.assertEqual(newer["description"], "A test pad")
        self.assertIn("ok:", quiet(template_index.cmd_validate, args())[1])
        _, out = quiet(template_index.cmd_sync_details, args())
        self.assertIn("nothing to update", out)


class MarkVerifiedTest(RepoTestCase):
    def mark(self, template="acme-pad", version=None, undo=False):
        return quiet(template_index.cmd_mark_verified, args(template=template, version=version, undo=undo))[1]

    def verified(self):
        return {v["version"]: v.get("verified") for v in self.read_index()["templates"][0]["versions"]}

    def test_the_latest_by_default_another_if_named(self):
        self.write_index([index_entry(versions=("1.0", "1.1"))])
        self.assertIn("acme-pad 1.1: verified", self.mark())
        self.assertEqual(self.verified(), {"1.0": None, "1.1": True})
        self.mark(version="1.0")
        self.assertEqual(self.verified(), {"1.0": True, "1.1": True})
        # Before the files, which stay as they were.
        v = self.read_index()["templates"][0]["versions"][1]
        self.assertEqual(list(v), ["version", "released", "verified", "thumbnail", "file"])
        self.assertEqual(v["file"], release_version("acme-pad", "1.1")["file"])

    def test_undo_removes_the_mark(self):
        self.write_index([index_entry()])
        self.mark()
        self.assertNotIn("still says", self.mark(undo=True))
        self.assertEqual(self.verified(), {"1.0": None})

    def test_undo_says_when_template_json_would_mark_it_again(self):
        self.add_template(verified=True)
        self.write_index([index_entry()])
        self.mark()
        self.assertIn('still says "verified": true', self.mark(undo=True))

    def test_only_a_released_version(self):
        self.write_index([index_entry()])
        for template, version in (("acme-pad", "2.0"), ("other", None)):
            with self.assertRaisesRegex(template_index.Error, "only a released version can be verified"):
                self.mark(template, version)


class ValidateTest(RepoTestCase):
    def validate(self):
        return quiet(template_index.cmd_validate, args())[1]

    def assert_invalid(self, text):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(template_index.Error):
            template_index.cmd_validate(args())
        self.assertIn(text, out.getvalue())

    def test_a_valid_repository(self):
        self.add_template()
        self.write_index([index_entry()])
        self.assertIn("ok: 1 templates, 1 in the index", self.validate())

    def test_template_problems_are_reported(self):
        self.add_template(version="1")
        self.assert_invalid("acme-pad: version '1' is not x.y")

    def test_stray_files_in_templates(self):
        self.write("templates/notes.txt", "x")
        self.assert_invalid("templates/notes.txt: not a folder")

    def test_the_index_format(self):
        self.write("templates.json", json.dumps({"format": 2, "templates": []}))
        self.assert_invalid("needs format 1")

    def test_index_entries(self):
        bad = index_entry(versions=("1.0", "1.1"), latest="1.0")
        bad["versions"].append(release_version("acme-pad", "1.0", released="yesterday"))
        bad["versions"][1]["file"]["url"] = "https://example.com/acme-pad.zip"
        bad["versions"][1]["thumbnail"]["sha256"] = "nope"
        self.write_index([bad, index_entry(), index_entry("Bad Id")])
        for text in (
            "latest is '1.0', its latest version is 1.1",
            "acme-pad 1.0 listed twice",
            "released is not",
            "file: url is not a release asset of acme-pad-1.1",
            "thumbnail: bad sha256",
            "acme-pad listed twice",
            "id 'Bad Id' is not an id",
        ):
            self.assert_invalid(text)

    def test_index_verified_is_true_or_false(self):
        self.add_template()
        entry = index_entry(versions=("1.0", "1.1"))
        entry["versions"][0]["verified"] = True
        entry["versions"][1]["verified"] = "yes"
        self.write_index([entry])
        self.assert_invalid("acme-pad 1.1: verified must be true or false")

    def test_index_engines(self):
        entry = index_entry(versions=("1.0", "1.1"))
        entry["versions"][0]["engines"] = {"app": ">=0.24.0"}
        entry["versions"][1]["engines"] = {"app": "newer"}
        self.write_index([entry])
        self.assert_invalid("acme-pad 1.1: engines.app 'newer' is not a version requirement")

    def test_a_folder_older_than_its_release(self):
        self.add_template(version="1.0")
        self.write_index([index_entry(versions=("1.0", "1.2"))])
        self.assert_invalid("older than the latest release 1.2")

    def test_details_of_a_released_version_must_be_copied_into_the_index(self):
        self.add_template(description="Changed")
        self.write_index([index_entry()])
        self.assert_invalid("description 'Changed' differs from templates.json's 'A test pad': copy it there")

    def test_a_new_version_may_change_them(self):
        self.add_template(version="1.1", description="Changed")
        self.write_index([index_entry()])
        self.validate()


class ChangedSinceReleaseTest(RepoTestCase):
    """With git: a released template's files can't change without a new version."""

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.folder = self.add_template()
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1.0", "--allow-empty")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "pad")
        self.git("tag", "acme-pad-1.0")
        self.write_index([index_entry()])

    def test_unchanged(self):
        self.assertFalse(template_index.changed_since_release("acme-pad", "1.0"))
        quiet(template_index.cmd_validate, args())

    def test_a_thumbnail_in_the_folder_doesnt_count(self):
        (self.folder / "thumbnail.jpg").write_bytes(b"x")
        self.assertFalse(template_index.changed_since_release("acme-pad", "1.0"))

    def test_a_changed_drawing(self):
        (self.folder / "template.svg").write_text(SVG.replace('r="12"', 'r="13"'))
        self.assertTrue(template_index.changed_since_release("acme-pad", "1.0"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(template_index.Error):
            template_index.cmd_validate(args())
        self.assertIn("changed since its release acme-pad-1.0", out.getvalue())

    def test_an_untracked_file_counts(self):
        (self.folder / "notes.txt").write_text("x")
        self.assertTrue(template_index.changed_since_release("acme-pad", "1.0"))

    def test_details_verified_and_the_readme_dont_count(self):
        config = json.loads((self.folder / "template.json").read_text())
        config.update(name="Pad 2", vendor="Other", model="P2", description="Better words", verified=True)
        (self.folder / "template.json").write_text(json.dumps(config, indent=4))
        (self.folder / "README.md").write_text("Measured with calipers")
        self.assertFalse(template_index.changed_since_release("acme-pad", "1.0"))
        # The rest of template.json does.
        config["page"]["orientation"] = "portrait"
        (self.folder / "template.json").write_text(json.dumps(config))
        self.assertTrue(template_index.changed_since_release("acme-pad", "1.0"))

    def test_a_setting_changed_to_an_equal_value_of_another_type_counts(self):
        config = json.loads((self.folder / "template.json").read_text())
        config["page"]["scale"] = 1
        (self.folder / "template.json").write_text(json.dumps(config))
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "scale")
        self.git("tag", "-f", "acme-pad-1.0")
        self.assertFalse(template_index.changed_since_release("acme-pad", "1.0"))
        for value in (1.0, True):
            config["page"]["scale"] = value
            (self.folder / "template.json").write_text(json.dumps(config))
            self.assertTrue(template_index.changed_since_release("acme-pad", "1.0"))

    def test_a_git_error_isnt_unchanged(self):
        failed = subprocess.CompletedProcess([], 128, b"", b"bad object")
        real = subprocess.run

        def run(cmd, **kw):
            return failed if cmd[1] == "diff" else real(cmd, **kw)

        with mock.patch.object(template_index.subprocess, "run", side_effect=run), \
             self.assertRaises(template_index.Error):  # fmt: skip
            template_index.changed_since_release("acme-pad", "1.0")

    def test_without_the_tag_nothing_is_known(self):
        self.git("tag", "-d", "acme-pad-1.0")
        self.assertIsNone(template_index.changed_since_release("acme-pad", "1.0"))
        _, out = quiet(template_index.cmd_validate, args())
        self.assertIn("::warning::acme-pad: no tag acme-pad-1.0 here", out)


class DownloadTest(RepoTestCase):
    def response(self, data):
        r = mock.MagicMock()
        r.__enter__.return_value.read.return_value = data
        return r

    def test_files_are_checked(self):
        data = b"thumbnail"
        digest = hashlib.sha256(data).hexdigest()
        with mock.patch("urllib.request.urlopen", return_value=self.response(data)):
            self.assertEqual(template_index.download(ASSET_URL, len(data), digest), data)
            with self.assertRaisesRegex(template_index.Error, "does not match"):
                template_index.download(ASSET_URL, len(data), "0" * 64)

    def test_only_release_assets_are_asked_for(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            for url in (
                "https://example.com/o/r/releases/download/acme-pad-1.0/t.jpg",
                "https://github.com/o/r/issues/1",
                "https://github.com/o/r/releases/download/acme-pad-1.0/../../../x",
                "https://github.com/o/r/releases/download/acme-pad-1.0/t.jpg?x=1",
                "https://github.com/../r/releases/download/acme-pad-1.0/t.jpg",
            ):
                with self.subTest(url=url), self.assertRaisesRegex(template_index.Error, "not a GitHub release asset"):
                    template_index.download(url, 1, "0" * 64)
        urlopen.assert_not_called()

    def test_a_thumbnail_stays_in_thumbnails(self):
        with self.assertRaisesRegex(template_index.Error, "not a template id"):
            template_index.thumbnail_path("../x", "1.0")
        with self.assertRaisesRegex(template_index.Error, "not a template id"):
            template_index.thumbnail_path("acme-pad", "1.0/../../x")

    def test_site_assets_writes_every_versions_thumbnail(self):
        data = b"thumbnail"
        entry = index_entry(versions=("1.0", "1.1"))
        for v in entry["versions"]:
            v["thumbnail"].update(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        self.write_index([entry])
        out = self.root / "site"
        with mock.patch("urllib.request.urlopen", return_value=self.response(data)):
            quiet(template_index.cmd_site_assets, args(out=str(out)))
        self.assertEqual(
            sorted(p.name for p in (out / "thumbnails").iterdir()), ["acme-pad-1.0.jpg", "acme-pad-1.1.jpg"]
        )


class PreviewTest(RepoTestCase):
    def test_the_working_trees_templates_with_their_files(self):
        self.add_template()
        self.write("site/index.html", "<html></html>")
        out = self.root / "preview"
        with mock.patch.object(template_index, "SITE", self.root / "site"), \
             mock.patch.object(template_index, "draw_thumbnail", return_value=FAKE_JPEG):  # fmt: skip
            quiet(template_index.cmd_preview, args(out=str(out)))
        index = json.loads((out / "templates.json").read_text())
        self.assertEqual(index["name"], "Test (preview)")
        [t] = index["templates"]
        v = t["versions"][0]
        self.assertEqual(v["changes"], "Not released yet")
        self.assertEqual((out / v["thumbnail"]["url"]).read_bytes(), FAKE_JPEG)
        self.assertTrue(zipfile.is_zipfile(out / v["file"]["url"]))
        self.assertTrue((out / "index.html").is_file())

    def test_other_files_are_left_out_with_a_warning(self):
        folder = self.add_template()
        (folder / "notes.txt").write_text("x")
        self.write("site/index.html", "<html></html>")
        out = self.root / "preview"
        with mock.patch.object(template_index, "SITE", self.root / "site"), \
             mock.patch.object(template_index, "draw_thumbnail", return_value=FAKE_JPEG):  # fmt: skip
            _, log = quiet(template_index.cmd_preview, args(out=str(out)))
        self.assertIn("acme-pad: ignored notes.txt", log)
        [t] = json.loads((out / "templates.json").read_text())["templates"]
        with zipfile.ZipFile(out / t["versions"][0]["file"]["url"]) as z:
            self.assertNotIn("notes.txt", " ".join(z.namelist()))

    def test_templates_with_problems_are_listed_too(self):
        self.add_template()
        self.add_template("broken", version="x")
        self.write("templates/unreadable/template.json", "{")
        self.add_template("Not An Id")
        self.write("site/index.html", "<html></html>")
        out = self.root / "preview"
        with mock.patch.object(template_index, "SITE", self.root / "site"), \
             mock.patch.object(template_index, "draw_thumbnail", return_value=FAKE_JPEG):  # fmt: skip
            _, log = quiet(template_index.cmd_preview, args(out=str(out)))
        self.assertIn("broken: listed with problems: version 'x' is not x.y", log)
        self.assertIn("skipped unreadable: can't read template.json", log)
        self.assertIn("skipped Not An Id: its folder name is not an id", log)
        index = json.loads((out / "templates.json").read_text())
        self.assertEqual([t["id"] for t in index["templates"]], ["acme-pad", "broken"])

    def test_its_other_released_versions_follow(self):
        self.add_template(version="1.2")
        self.write_index([index_entry(versions=("1.0", "1.2"))])
        self.write("site/index.html", "<html></html>")
        out = self.root / "preview"
        with mock.patch.object(template_index, "SITE", self.root / "site"), \
             mock.patch.object(template_index, "draw_thumbnail", return_value=FAKE_JPEG), \
             mock.patch.object(template_index, "download", return_value=FAKE_JPEG):  # fmt: skip
            quiet(template_index.cmd_preview, args(out=str(out)))
        [t] = json.loads((out / "templates.json").read_text())["templates"]
        self.assertEqual(t["latest"], "1.2")
        self.assertEqual([v["version"] for v in t["versions"]], ["1.2", "1.0"])
        self.assertEqual(t["versions"][0]["file"]["url"], "files/acme-pad-1.2.zip")
        self.assertTrue(t["versions"][1]["file"]["url"].startswith("https://github.com/"))
        self.assertTrue((out / "thumbnails" / "acme-pad-1.0.jpg").is_file())

    def test_a_template_that_cant_be_drawn_gets_a_blank_thumbnail(self):
        self.add_template()
        self.add_template("bad", svg=SVG.replace('r="12"', 'r="12mm"'))
        self.write("site/index.html", "<html></html>")
        out = self.root / "preview"
        with mock.patch.object(template_index, "SITE", self.root / "site"):
            _, log = quiet(template_index.cmd_preview, args(out=str(out)))
        self.assertIn("bad: can't draw its thumbnail", log)
        self.assertIn("listed with a blank thumbnail", log)
        index = json.loads((out / "templates.json").read_text())
        self.assertEqual([t["id"] for t in index["templates"]], ["acme-pad", "bad"])
        bad = index["templates"][1]["versions"][0]
        self.assertTrue((out / bad["thumbnail"]["url"]).read_bytes().startswith(b"\xff\xd8"))


class ServeTest(unittest.TestCase):
    def test_nothing_is_cached(self):
        class Quiet(template_index.NoCacheHandler):
            def log_message(self, *a):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "index.js").write_text("ok")
            handler = functools.partial(Quiet, directory=tmp)
            with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                url = f"http://127.0.0.1:{server.server_address[1]}/index.js"
                with urllib.request.urlopen(url, timeout=10) as r:
                    self.assertEqual(r.headers["Cache-Control"], "no-store")
                    self.assertEqual(r.read(), b"ok")
                server.shutdown()


PUB = "https://example.com/templates.json"


def pushed_zip(**extra):
    """A template as the app exports it: its files in one top folder."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("Acme - New/template.json", json.dumps(config(**extra)))
        z.writestr("Acme - New/template.svg", SVG)
    return out.getvalue()


class UploadServerTest(RepoTestCase):
    """make serve's upload API, on a server on port 0 serving a preview of self.root."""

    def setUp(self):
        super().setUp()
        self.add_template()
        self.write("site/index.html", "<html></html>")
        # Quiet: the preview's and the server's logs go to sys.stdout and sys.stderr.
        for patcher in (
            mock.patch.object(template_index, "SITE", self.root / "site"),
            mock.patch.object(template_index, "draw_thumbnail", return_value=FAKE_JPEG),
            mock.patch.object(template_index, "download", return_value=FAKE_JPEG),
            mock.patch("sys.stdout", io.StringIO()),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.out = self.root / "preview"
        template_index.rebuild_preview(self.out)
        server = template_index.upload_server(self.out, 0, PUB)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, path, data=None, headers=None):
        """(status, JSON body) of a request to the server."""
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers or {})
        try:
            with self.opener.open(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def put(self, path, data, headers=None):
        return self.request("PUT", path, data, {"Content-Type": "application/zip", **(headers or {})})

    def preview_ids(self):
        return [t["id"] for t in json.loads((self.out / "templates.json").read_text())["templates"]]

    def test_get_says_uploads_are_accepted(self):
        self.assertEqual(
            self.request("GET", "/api/upload"), (200, {"format": 1, "published": PUB, "templates": ["acme-pad"]})
        )

    def test_the_page_is_still_served(self):
        with self.opener.open(self.url + "/index.html", timeout=10) as r:
            self.assertEqual(r.read(), b"<html></html>")

    def test_put_writes_and_rebuilds_the_preview(self):
        status, body = self.put("/api/upload/acme-new", pushed_zip())
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "acme-new")
        self.assertTrue(body["created"])
        self.assertTrue((self.root / "templates/acme-new/template.json").is_file())
        self.assertEqual(self.preview_ids(), ["acme-new", "acme-pad"])
        self.assertTrue((self.out / "controllers.json").is_file())
        self.assertFalse(self.out.with_name("preview.new").exists())

    def test_browser_requests_are_refused(self):
        for method, headers in (
            ("PUT", {"Origin": "https://evil.example"}),
            ("PUT", {"Host": "evil.example:1234"}),
            ("PUT", {"Content-Type": "text/plain"}),
            ("GET", {"Origin": "https://evil.example"}),
            ("GET", {"Host": "evil.example:1234"}),
        ):
            with self.subTest(method=method, headers=headers):
                if method == "PUT":
                    status, body = self.put("/api/upload/acme-new", pushed_zip(), headers)
                else:
                    status, body = self.request("GET", "/api/upload", headers=headers)
                self.assertEqual(status, 403)
                self.assertIn("error", body)
        self.assertFalse((self.root / "templates/acme-new").exists())

    def test_localhost_is_accepted(self):
        port = self.url.rsplit(":", 1)[1]
        self.assertEqual(self.request("GET", "/api/upload", headers={"Host": f"localhost:{port}"})[0], 200)

    def test_too_large_is_refused_before_reading(self):
        headers = {"Content-Length": str(template_upload.MAX_UPLOAD + 1)}
        status, body = self.put("/api/upload/acme-new", b"x", headers)
        self.assertEqual(status, 413)
        self.assertIn("error", body)
        self.assertFalse((self.root / "templates/acme-new").exists())

    def test_a_refused_push_still_sending_gets_its_answer(self):
        # More than the socket buffers hold: the client is still sending when it is refused.
        body = b"x" * (32 * 1024 * 1024)
        with mock.patch.object(template_upload, "MAX_UPLOAD", 1024):
            self.assertEqual(self.put("/api/upload/acme-new", body)[0], 413)
        self.assertEqual(self.put("/api/upload/acme-new", body, {"Origin": "https://evil.example"})[0], 403)

    def test_malformed_templates_do_not_stop_the_rebuild(self):
        malformed: list[dict] = [
            {"elements": ["outline"]},
            {"elements": 3},
            {"elements": [{"kind": [], "id": []}]},
            {"page": {"size": ["A4"]}},
            {"page": {"size": [1, 10000000]}},
            {"page": []},
        ]
        for i, extra in enumerate(malformed):
            with self.subTest(extra=extra):
                pushed = io.BytesIO()
                with zipfile.ZipFile(pushed, "w") as z:
                    z.writestr("template.json", json.dumps(config(**extra)))
                    z.writestr("template.svg", SVG)
                status, body = self.put(f"/api/upload/acme-bad{i}", pushed.getvalue())
                self.assertEqual(status, 200)
                self.assertTrue(body["problems"])
                self.assertEqual(body["warnings"], [])
                self.assertIn(f"acme-bad{i}", self.preview_ids())

    def test_a_push_does_not_retry_a_missing_thumbnail(self):
        self.add_template(version="1.2")
        self.indexed_thumbnail(FAKE_JPEG)
        (self.out / "thumbnails/acme-pad-1.0.jpg").unlink(missing_ok=True)
        with mock.patch.object(template_index, "download", side_effect=template_index.Error("offline")) as download:
            template_index.rebuild_preview(self.out)
        self.assertEqual(download.call_args.kwargs["attempts"], 1)

    def test_a_bad_zip_is_400_with_its_error(self):
        self.assertEqual(self.put("/api/upload/acme-new", b"not a zip")[0], 400)
        status, body = self.put("/api/upload/Not-An-Id", pushed_zip())
        self.assertEqual(status, 400)
        self.assertIn("not a template id", body["error"])

    def test_an_answer_never_holds_html_from_the_request(self):
        req = urllib.request.Request(self.url + "/api/<script>&", method="GET")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.opener.open(req, timeout=10)
        with caught.exception as e:
            body = e.read()
            self.assertEqual(e.headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn(b"<", body)
        self.assertIn("/api/<script>&", json.loads(body)["error"])

    def test_only_an_id_and_a_version_reach_git(self):
        for template_id, version in (("--output=x", "1.0"), ("acme-pad", "1.0\n"), ("acme-pad", "--x")):
            with (
                self.subTest(id=template_id, version=version),
                mock.patch.object(subprocess, "run", side_effect=AssertionError("git ran")),
                self.assertRaises(template_index.Error),
            ):
                template_index.changed_since_release(template_id, version)

    def test_other_api_paths_are_404(self):
        self.assertEqual(self.request("GET", "/api/other")[0], 404)
        self.assertEqual(self.put("/api/upload/", pushed_zip())[0], 404)
        self.assertEqual(self.put("/index.html", pushed_zip())[0], 405)

    def test_two_pushes_at_once_both_land(self):
        real = template_index.rebuild_preview
        active, overlaps = [], []

        def rebuild(out):
            active.append(1)
            if len(active) > 1:
                overlaps.append(len(active))
            time.sleep(0.05)
            try:
                real(out)
            finally:
                active.pop()

        results = {}

        def push(template_id):
            results[template_id] = self.put(f"/api/upload/{template_id}", pushed_zip())[0]
            results[template_id + " served"] = (self.out / "templates.json").is_file()

        with mock.patch.object(template_index, "rebuild_preview", rebuild):
            threads = [threading.Thread(target=push, args=(i,)) for i in ("acme-a", "acme-b")]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(results, {"acme-a": 200, "acme-b": 200, "acme-a served": True, "acme-b served": True})
        self.assertEqual(overlaps, [])
        self.assertEqual(self.preview_ids(), ["acme-a", "acme-b", "acme-pad"])

    def indexed_thumbnail(self, data):
        thumb = {"sha256": template_index.sha256(data), "size": len(data)}
        entry = index_entry(versions=("1.0", "1.2"))
        entry["versions"][0]["thumbnail"].update(thumb)
        self.write_index([entry])

    def test_released_thumbnails_are_reused_not_downloaded_again(self):
        self.add_template(version="1.2")
        self.indexed_thumbnail(FAKE_JPEG)
        template_index.rebuild_preview(self.out)
        with mock.patch.object(template_index, "download", side_effect=AssertionError("downloaded")):
            template_index.rebuild_preview(self.out)
        self.assertEqual((self.out / "thumbnails/acme-pad-1.0.jpg").read_bytes(), FAKE_JPEG)

    def test_a_served_thumbnail_that_is_not_the_indexed_one_is_downloaded(self):
        self.add_template(version="1.2")
        self.indexed_thumbnail(FAKE_JPEG)
        template_index.rebuild_preview(self.out)
        (self.out / "thumbnails/acme-pad-1.0.jpg").write_bytes(b"corrupt")
        template_index.rebuild_preview(self.out)
        self.assertEqual((self.out / "thumbnails/acme-pad-1.0.jpg").read_bytes(), FAKE_JPEG)

    def test_a_failed_swap_keeps_the_served_preview(self):
        real = pathlib.Path.replace

        def replace(p, target):
            if p.name == "preview.new":
                raise OSError("swap failed")
            return real(p, target)

        with mock.patch.object(pathlib.Path, "replace", replace), self.assertRaises(OSError):
            template_index.rebuild_preview(self.out)
        self.assertTrue((self.out / "templates.json").is_file())
        self.assertFalse(self.out.with_name("preview.old").exists())

    def test_an_unreadable_zip_is_400(self):
        for error in (RuntimeError("encrypted"), NotImplementedError("compression")):
            with self.subTest(error=error), mock.patch.object(template_upload, "write_upload", side_effect=error):
                status, body = self.put("/api/upload/acme-new", pushed_zip())
                self.assertEqual(status, 400)
                self.assertIn("error", body)

    def test_an_unexpected_failure_is_500_with_json(self):
        with mock.patch.object(template_upload, "write_upload", side_effect=OSError("disk full")):
            status, body = self.put("/api/upload/acme-new", pushed_zip())
        self.assertEqual(status, 500)
        self.assertIn("disk full", body["error"])

    def test_a_failing_rebuild_is_a_warning(self):
        with mock.patch.object(template_index, "rebuild_preview", side_effect=ValueError("boom")):
            status, body = self.put("/api/upload/acme-new", pushed_zip())
        self.assertEqual(status, 200)
        self.assertTrue(any("boom" in w for w in body["warnings"]))

    def test_a_missing_content_length_is_400(self):
        host, port = self.url.removeprefix("http://").split(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=10)
        conn.putrequest("PUT", "/api/upload/acme-new")
        conn.putheader("Content-Type", "application/zip")
        conn.endheaders()
        response = conn.getresponse()
        self.assertEqual(response.status, 400)
        self.assertIn("Content-Length", json.loads(response.read())["error"])
        conn.close()


class PullRequestTest(RepoTestCase):
    def test_the_body_links_the_release(self):
        body = template_index.pr_body("acme-pad-1.0", "o/r", index_entry())
        self.assertIn("https://github.com/o/r/releases/tag/acme-pad-1.0", body)
        self.assertIn('"id": "acme-pad"', body)

    def test_publish_uses_a_draft_first(self):
        calls = []

        def run(*a, **k):
            calls.append(a)
            return ""

        with mock.patch.object(template_index, "run", side_effect=run), \
             mock.patch.object(template_index, "release_draft", return_value=None):  # fmt: skip
            quiet(template_index.cmd_publish, args(tag="t-1.0", notes="n.md", title="T 1.0", files=["a", "b"]))
        self.assertEqual([c[2] for c in calls], ["create", "upload", "edit"])
        self.assertIn("--draft", calls[0])

    def test_a_published_release_is_never_redone(self):
        with mock.patch.object(template_index, "release_draft", return_value=False), \
             self.assertRaisesRegex(template_index.Error, "already published"):  # fmt: skip
            template_index.cmd_unpublished(args(tag="t-1.0"))


class RealTemplatesTest(unittest.TestCase):
    """The repository's own templates and index."""

    def test_they_validate(self):
        quiet(template_index.cmd_validate, args())

    def test_every_template_draws(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow isn't installed")
        for folder in template_index.template_dirs():
            data = template_index.draw_thumbnail(folder)
            self.assertTrue(data.startswith(b"\xff\xd8"), folder.name)


if __name__ == "__main__":
    unittest.main()
