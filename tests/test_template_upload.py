"""Tests of scripts/template_upload.py: writing a pushed zip into templates/<id>/, on throwaway
repositories (tests/repo.py)."""

import io
import json
import pathlib
import stat
import subprocess
import unittest
import zipfile
from unittest import mock

import template_upload

import template_index
from tests.repo import SVG, RepoTestCase, config, index_entry

TOP = "Acme - Pad - imported"
REFERENCE = {"file": "old.png", "center": [0, 0], "size": [1, 1]}


def app_zip(files, extra=None, top=TOP, link=None):
    """A zip as the app exports one: the files under one top folder. extra is the name of one
    more entry, link the name of a symlink entry."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(f"{top}/{name}" if top else name, data)
        if extra:
            z.writestr(extra, b"x")
        if link:
            info = zipfile.ZipInfo(f"{top}/{link}")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, "template.svg")
    return out.getvalue()


def good_zip(**extra):
    return app_zip({"template.json": json.dumps(config(**extra)), "template.svg": SVG})


class WriteUploadTest(RepoTestCase):
    def folder(self, template_id="acme-pad"):
        return self.root / "templates" / template_id

    def test_a_new_template_is_written_with_only_its_files(self):
        cfg = json.dumps(config())
        pushed = app_zip({"template.json": cfg, "template.svg": SVG, "thumbnail.jpg": b"x", "imported.json": b"{}"})
        r = template_upload.write_upload("acme-pad", pushed)
        self.assertEqual(r["id"], "acme-pad")
        self.assertTrue(r["created"])
        self.assertEqual(r["problems"], [])
        self.assertEqual(sorted(p.name for p in self.folder().iterdir()), ["template.json", "template.svg"])
        self.assertEqual(sorted(r["ignored"]), ["imported.json", "thumbnail.jpg"])

    def test_a_zip_without_a_top_folder_is_accepted(self):
        pushed = app_zip({"template.json": json.dumps(config()), "template.svg": SVG}, top="")
        self.assertTrue(template_upload.write_upload("acme-pad", pushed)["created"])

    def test_hidden_files_and_macos_entries_are_skipped_silently(self):
        pushed = app_zip(
            {"template.json": json.dumps(config()), "template.svg": SVG, ".DS_Store": b"x"},
            extra="__MACOSX/" + TOP + "/._template.svg",
        )
        self.assertEqual(template_upload.write_upload("acme-pad", pushed)["ignored"], [])

    def test_replacing_keeps_the_readme_and_the_repository_name(self):
        folder = self.add_template(reference=REFERENCE)
        (folder / "old.png").write_bytes(b"old")
        (folder / "README.md").write_text("Measured")
        cfg = config(name="Pad - imported", reference={**REFERENCE, "file": "new.png"})
        pushed = app_zip({"template.json": json.dumps(cfg), "template.svg": SVG, "new.png": b"new"})
        r = template_upload.write_upload("acme-pad", pushed)
        self.assertFalse(r["created"])
        self.assertEqual(r["problems"], [])
        self.assertEqual(json.loads((folder / "template.json").read_text())["name"], "Pad")
        self.assertTrue((folder / "README.md").exists())
        self.assertFalse((folder / "old.png").exists())
        self.assertEqual((folder / "new.png").read_bytes(), b"new")
        self.assertEqual([p.name for p in self.folder().parent.iterdir()], ["acme-pad"])

    def test_replacing_overwrites_uncommitted_changes(self):
        folder = self.add_template()
        (folder / "template.svg").write_text("local edit")
        template_upload.write_upload("acme-pad", good_zip())
        self.assertEqual((folder / "template.svg").read_text(), SVG)

    def test_unsafe_entries_are_refused_and_nothing_written(self):
        for name in ("../evil.txt", "/abs/template.json", "x/../../evil", "..\\evil"):
            with self.subTest(name=name), self.assertRaises(template_index.Error):
                template_upload.write_upload(
                    "acme-pad", app_zip({"template.json": json.dumps(config()), "template.svg": SVG}, extra=name)
                )
        with self.assertRaises(template_index.Error):
            pushed = app_zip({"template.json": json.dumps(config()), "template.svg": SVG}, link="link")
            template_upload.write_upload("acme-pad", pushed)
        self.assertFalse(self.folder().exists())
        self.assertEqual(list((self.root / "templates").iterdir()), [])

    def test_a_top_folder_may_have_a_colon_but_not_a_drive_letter(self):
        files = {"template.json": json.dumps(config()), "template.svg": SVG}
        self.assertTrue(template_upload.write_upload("acme-pad", app_zip(files, top="Acme: Pad - imported"))["created"])
        with self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", app_zip(files, extra="C:/evil.txt"))

    def test_the_apps_own_files_are_never_a_reference(self):
        for name in ("imported.json", "source.json"):
            with self.subTest(name=name):
                cfg = config(reference={**REFERENCE, "file": name})
                r = template_upload.write_upload(
                    "acme-pad", app_zip({"template.json": json.dumps(cfg), "template.svg": SVG, name: b"{}"})
                )
                self.assertIn(name, r["ignored"])
                self.assertFalse((self.folder() / name).exists())

    def test_bad_ids_and_non_zips_are_refused(self):
        for bad in ("Acme", "a--b", "../x", ""):
            with self.subTest(id=bad), self.assertRaises(template_index.Error):
                template_upload.write_upload(bad, good_zip())
        with self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", b"not a zip")

    def test_too_big_is_refused(self):
        with mock.patch.object(template_upload, "MAX_UPLOAD", 10), self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", good_zip())

    def test_no_or_several_templates_are_refused(self):
        with self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", app_zip({"template.svg": SVG}))
        both = io.BytesIO()
        with zipfile.ZipFile(both, "w") as z:
            for top in ("a", "b"):
                z.writestr(f"{top}/template.json", json.dumps(config()))
                z.writestr(f"{top}/template.svg", SVG)
        with self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", both.getvalue())

    def test_an_unreadable_config_or_drawing_is_refused(self):
        for files in (
            {"template.json": "{", "template.svg": SVG},
            {"template.json": "[]", "template.svg": SVG},
            {"template.json": json.dumps(config())},
            {"template.json": json.dumps(config()), "template.svg": "<svg"},
        ):
            with self.subTest(files=list(files)), self.assertRaises(template_index.Error):
                template_upload.write_upload("acme-pad", app_zip(files))
        self.assertFalse(self.folder().exists())

    def test_problems_are_returned_and_the_template_written_anyway(self):
        r = template_upload.write_upload("acme-pad", good_zip(version="1"))
        self.assertTrue(r["problems"])
        self.assertTrue((self.folder() / "template.json").exists())

    def test_a_kept_symlink_refuses_the_push_before_anything_is_replaced(self):
        folder = self.add_template()
        (folder / "link").symlink_to("/etc/hostname")
        before = (folder / "template.json").read_bytes()
        with self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", good_zip(description="New"))
        self.assertEqual((folder / "template.json").read_bytes(), before)
        self.assertEqual([p.name for p in folder.parent.iterdir()], ["acme-pad"])

    def test_an_element_id_that_is_not_text_is_a_problem(self):
        r = template_upload.write_upload("acme-pad", good_zip(elements=[{"kind": "outline", "id": []}]))
        self.assertTrue(any("id is missing" in p for p in r["problems"]))

    def test_a_reference_outside_the_folder_is_a_problem_and_never_a_file(self):
        secret = self.write("secret.txt", "secret")
        for name in (str(secret), "../../secret.txt"):
            with self.subTest(name=name):
                r = template_upload.write_upload("acme-pad", good_zip(reference={**REFERENCE, "file": name}))
                self.assertTrue(any("reference.file" in p for p in r["problems"]))
                t = template_index.read_template(self.folder(), problems=[])
                self.assertEqual(t["files"], ["template.json", "template.svg"])

    def test_a_reference_still_named_but_not_pushed_is_kept(self):
        folder = self.add_template(reference=REFERENCE)
        (folder / "old.png").write_bytes(b"old")
        r = template_upload.write_upload("acme-pad", good_zip(reference=REFERENCE))
        self.assertEqual(r["problems"], [])
        self.assertEqual((folder / "old.png").read_bytes(), b"old")

    def test_a_push_stopped_in_its_swap_is_recovered_by_the_next(self):
        folder = self.add_template()
        (folder / "README.md").write_text("Measured")
        folder.replace(folder.with_name(".acme-pad.replaced"))
        r = template_upload.write_upload("acme-pad", good_zip())
        self.assertFalse(r["created"])
        self.assertEqual((folder / "README.md").read_text(), "Measured")
        self.assertEqual([p.name for p in folder.parent.iterdir()], ["acme-pad"])

    def test_what_validate_refuses_is_a_problem(self):
        self.write_index([index_entry(versions=("1.0", "1.2"))])
        folder = self.add_template()
        (folder / "notes.txt").write_text("x")
        r = template_upload.write_upload("acme-pad", good_zip())
        self.assertTrue(any("older than the latest release 1.2" in p for p in r["problems"]))
        self.assertTrue(any("notes.txt" in p for p in r["problems"]))
        changed = template_upload.write_upload("acme-pad", good_zip(version="1.2", description="New"))
        self.assertTrue(any("description" in p for p in changed["problems"]))

    def test_an_unreadable_index_is_a_warning(self):
        self.write("templates.json", "{")
        r = template_upload.write_upload("acme-pad", good_zip())
        self.assertTrue(any("templates.json" in w for w in r["warnings"]))

    def test_a_failed_write_leaves_the_folder_as_it_was(self):
        folder = self.add_template()
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        real = pathlib.Path.replace

        def replace(src, dst):
            if str(dst) == str(folder) and src.name.endswith(".upload"):
                raise OSError("disk full")
            return real(src, dst)

        with mock.patch.object(pathlib.Path, "replace", replace), self.assertRaises(template_index.Error):
            template_upload.write_upload("acme-pad", good_zip(description="New"))
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, before)
        self.assertEqual([p.name for p in folder.parent.iterdir()], ["acme-pad"])


class ReleasedWarningTest(RepoTestCase):
    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)

    def test_a_released_version_changed_is_a_warning(self):
        self.add_template()
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "pad")
        self.git("tag", "acme-pad-1.0")
        same = template_upload.write_upload("acme-pad", good_zip())
        self.assertEqual(same["warnings"], [])
        changed = app_zip({"template.json": json.dumps(config()), "template.svg": SVG.replace('r="12"', 'r="13"')})
        warnings = template_upload.write_upload("acme-pad", changed)["warnings"]
        self.assertTrue(any("1.0" in w for w in warnings))

    def test_a_released_version_without_its_tag_is_a_warning(self):
        self.write_index([index_entry()])
        warnings = template_upload.write_upload("acme-pad", good_zip())["warnings"]
        self.assertTrue(any("tag" in w for w in warnings))

    def test_without_the_tag_there_is_no_warning(self):
        self.assertEqual(template_upload.write_upload("acme-pad", good_zip())["warnings"], [])


if __name__ == "__main__":
    unittest.main()
