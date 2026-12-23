# Design

Status: built (the scripts, the workflows and the browsing page), nothing released yet. How this repository holds, checks, releases and
publishes the official templates of [Artwork Creator](https://github.com/bzhmaddog/artwork-creator-app). What the app does with them
(the Manage templates window, installing, updating) is in the app's
[template repository design](https://github.com/bzhmaddog/artwork-creator-app/blob/main/docs/template-repository.md).

The repository follows the model of
[artwork-creator-plugins](https://github.com/bzhmaddog/artwork-creator-plugins): files on
immutable GitHub Releases, one "Index" pull request per release, and an index published on
GitHub Pages. Only GitHub is used; there is no server.

## Layout

```text
templates/
  cosmox-t16/
    template.json
    template.svg
    reference.png        (optional: the template editor's reference)
    thumbnail.jpg        (ignored: the release draws its own)
    README.md            (optional: source of the measurements, notes)
templates.json           the index, updated by the "Index" pull requests
controllers/             the controllers database: vendors/<id>.json, schema/ (its README)
scripts/
  template_index.py      checks, release steps, index pull request, Pages assets, preview
  template_upload.py     writes a template pushed by the app into templates/<id>/
  thumbnail.py           draws a template's thumbnail (Pillow)
  controllers.py         checks, formats and merges the controllers database
tests/                   the scripts' tests (make test)
Makefile                 make check, make serve, make tag, make release
.github/workflows/
  ci.yml                 validate, lint and test on every push and pull request
  release.yml            on a tag: zip, release, index pull request
  pages.yml              publishes templates.json, controllers.json and a browse page
  sonar.yml              SonarQube Cloud analysis, with the scripts' test coverage
site/                    the browse page (like the plugins repository's)
LICENSE                  the templates' license, CC BY-NC-SA 4.0
LICENSE-CODE             the scripts' and the page's license, PolyForm Noncommercial 1.0.0
```

- A template's **id** is its folder name: lowercase, `a-z0-9-`, unique in the repository.
  It never changes once released.
- Each template folder is a template as the app reads it (see "Template file format" in
  [specs.md](https://github.com/bzhmaddog/artwork-creator-app/blob/main/docs/specs.md#template-file-format)): an SVG with `template.json`. DXF templates
  are not accepted: open them in the template editor and save them as SVG first.
- `scripts/template_index.py` mirrors the plugins repository's `scripts/plugin_index.py`
  (`resolve`, `prepare`, `verify`, `unpublished`, `publish`, `merge`,
  `pull-request`, `validate`), with `build` (the zip and the thumbnail) in place of the
  per-system builds, `site-assets` for the Pages workflow and `preview` for `make serve`.

## Versions

- A template's version is the `version` of its `template.json`, in the app's `x.y` form
  (the template check already requires it). Tags are `<id>-<x.y>`, such as
  `cosmox-t16-1.2`. The release workflow's tag pattern is `*-[0-9]*.[0-9]*`.
- The tag must match the folder's version, and that version must not be released yet
  (`resolve` and `unpublished`, as for plugins).
- CI refuses a pull request that changes what makes a released template (its drawing, its
  reference, or `template.json`'s other settings) without raising its version. Its details
  (`template.json`'s name, vendor, model and description), `verified` and its `README.md`
  change without one: `make sync-details` copies the details (and a `verified` set) into
  `templates.json` in the same pull request. The zip of the version released keeps the
  details it had.
- The tag's annotation becomes the version's `changes`.

## The index: `templates.json` (format 1)

```json
{
  "format": 1,
  "name": "Artwork Creator official templates",
  "templates": [
    {
      "id": "cosmox-t16",
      "name": "T16",
      "vendor": "Cosmox",
      "model": "T16",
      "description": "16-button arcade controller",
      "latest": "1.2",
      "versions": [
        {
          "version": "1.2",
          "released": "2026-12-05",
          "changes": "Menu buttons moved 2 mm to the left",
          "verified": true,
          "thumbnail": { "url": "https://github.com/.../cosmox-t16-1.2/thumbnail.jpg", "sha256": "...", "size": 24000 },
          "file": { "url": "https://github.com/.../cosmox-t16-1.2/cosmox-t16.zip", "sha256": "...", "size": 6789 }
        }
      ]
    }
  ]
}
```

- The app reads it with the same rules as the plugins index (`src/render/effects/repository.rs`
  in the app): unknown fields are
  ignored, and a template or version this app can't read is left out while the rest is
  kept. A version has `engines.app` (Cargo's syntax, such as `">=0.24.0"`) when its
  template needs a newer app than the oldest that reads the index: the app then offers it
  only if it meets it. The release copies it from `template.json`'s optional
  `"engines": {"app": "..."}`, which the template's author sets when the template uses
  something older apps would misread, and which, like any change, takes a new version.
  Versions without it work with every app that reads the index.
- The index holds what is needed to list, search and choose a template before downloading
  it, nothing more: no author or license (one license covers the repository), and no
  homepage (the explorer's `#<id>` page is the template's page). The geometry, variables
  and formulas stay in the zip, so the index stays small although the app downloads it
  whenever the window opens.
- `name`, `vendor`, `model` (optional: the controller it fits) and `description` come
  from `template.json` (those of the latest
  version). `validate` checks that they agree. Everything else about a template (its page,
  elements, colors, translations) is in its zip, which is small and downloaded only when
  someone opens or installs it.
- `thumbnail` is the one the release generated (see [Thumbnails](#thumbnails)).
- `verified`: `true` when the version was printed and checked on the controller (it
  fits); absent (or `false`) when not. It belongs to the version, not the template. The
  template's author sets it by hand in `template.json` (`"verified": true`), and the
  release copies it into the version, as it does `engines`; the author clears it, or
  leaves it out, when raising the version of a template not printed again. A version found
  to fit after its release is marked in `templates.json` only, the one field of a version
  changed after its release: `make mark-verified TEMPLATE=<id> [VERSION=<x.y>]` (the
  latest by default; `UNDO=1` removes it), committed in a pull request like any change.
  The app shows it on the version (and records it in an installed template's
  `source.json`); older apps ignore it.
- The zip has the layout `archive::export` writes: the files in a folder named by the
  template's id (`template.json`, `template.svg`, the reference if any, and the thumbnail
  the release drew). The app's import reads it unchanged. Its files have a fixed date, so
  the same template always makes the same zip.
- This format is the contract with the app: a change that older apps would misread needs a
  new `format` number.

## Checking templates

`template_index.py validate` (CI, `make check`, the pre-commit hook on the staged files, and the Release workflow before it publishes)
checks every template folder and the index:

- The folder name is an id; the folder holds only `template.json`, `template.svg`, the
  reference `template.json` names, `README.md` and `thumbnail.jpg` (hidden files aside).
- `template.json`: a name, an `x.y` version, a page (`size` and `orientation`), an
  optional one-line description, elements of kind `outline` (exactly one) or `holes`,
  each naming a group of `template.svg`, once, with an optional `#rrggbb` color (holes
  optionally `optional`, which a project can leave out, and `off_by_default`, both true
  or false; `off_by_default` only with `optional`), and
  `texts` mapping languages to catalogs, and an optional `engines`: `{"app": "<version
  requirement>"}`, and an optional `verified`, true or false (see the index).
- `templates.json`: format 1, ids, versions, dates, `latest`, `engines`, `verified` (true or
  false), and every file a release
  asset of its version's tag, with a SHA-256 and a size.
- A template at its latest released version has the same name, vendor, model and
  description as the index (`make sync-details` copies them there), and the same files as
  its release's tag (`git diff` against the tag), `template.json` compared without those
  details and `verified`, and `README.md` left out. Without
  the tag there is nothing to compare with, so `validate` warns, `make validate` and
  `make check` fetch the tags first (keeping the local ones, with a warning, when offline),
  `make tag` and `make release` refuse to go on without fetching them, and the workflows
  check out with every tag.

The geometry (one closed outline, holes inside it and apart from each other, everything on
the page) is the app's template check (`src/template/check.rs` in the app), not ported: open
a template in the template editor before releasing it. Once the app has a command-line check,
CI can run it on every template too.

## Releasing

1. Change `templates/<id>/`, raise its `version`, open a pull request, and merge it.
2. `make release TEMPLATE=<id> MSG="<changes>"` validates, reads the version, creates the
   annotated tag `<id>-<version>` with the changes as its message, and pushes it (`make tag`
   only tags).
3. `release.yml` validates the commit, draws the thumbnail (`scripts/thumbnail.py`), zips
   the template with it, attaches the zip and `thumbnail.jpg` to a GitHub Release, downloads them back to check their SHA-256, and
   opens an "Index <id>-<version>" pull request that adds the version to `templates.json`.
4. Merging that pull request triggers `pages.yml`, which publishes
   `https://bzhmaddog.github.io/artwork-creator-templates/templates.json` and the browse
   page.

Turn on release immutability (Settings > General > Releases), as in the plugins
repository, so a URL in the index always serves the bytes its hash describes.

The app reads the index from that Pages address only, never from `main`.

## Thumbnails

A template's thumbnail is always drawn, never supplied: authors can't use images of their
own.

- The release draws it with `scripts/thumbnail.py` and ships it in the zip and on the
  release: the page in white (512 px wide), the template's frame centered on it as the app
  places it, the holes then the outline in their elements' colors, 1.5 px lines, without
  the optional holes that are off by default. A `thumbnail.jpg` in the folder is never used, so a hand-made image never ships.
- The script reads the SVG as the app reads outlines: paths (every command), basic shapes,
  transforms, the viewBox and units. Text, images and fills are ignored.
- CI draws every template's thumbnail too, as an artifact to look at before a release.
  `make thumbnail TEMPLATE=<id>` draws one locally, into `dist/`.
- The app will write `thumbnail.jpg` when it saves a template (the app's design). The
  repository ignores that file, and the app's drawing could later replace the script.

## Explorer (GitHub Pages)

`site/`, published by `pages.yml` at `https://bzhmaddog.github.io/artwork-creator-templates/`,
like the plugins repository's site (a static page that fetches the index and builds a
card per entry; no build step):

- A grid of cards: a title line (the template's name, its latest version, and a blue
  rosette with a check when that version is verified, its tooltip saying what it means),
  then the thumbnail with the vendor, the model and the description beside it, from its top.
- A **Vendor** and a **Model** field narrow the list, as typed (the names starting with
  it) or picked from their suggestions (a Bootstrap dropdown menu under the field, drawn
  by the page rather than a `<datalist>`, so it follows the page's theme: Up and Down go
  through it, Enter or a click takes a value, Esc closes it): every vendor and model of the controllers
  database published next to the index (`controllers.json`), with templates or not, the
  models being those of the vendor typed (all while none is); a model the vendor doesn't
  make is cleared when the vendor changes. A vendor is also found by another name it sold
  under (Haute42 for Cosmox). Without the database, only the vendors and models of the
  templates are suggested, and vendors are found by name only. When nothing is left, the
  page says "No templates match your filters." The search (name, vendor, model,
  description) looks only among the templates they leave.
- A template's page (`#<id>`): the thumbnail large, its description, the versions (each
  verified one after the rosette) and what changed, a **Download** button (the zip, to import with Tools > Templates > Import
  template...), and how to install it from the app.
- Images are served by the site itself: `pages.yml` downloads each version's thumbnail
  listed in the index, checks their SHA-256 and copies them into the site, as
  `thumbnails/<id>-<version>.jpg` (`template_index.py site-assets`).
  Release assets can't be used in an `<img>` directly: GitHub serves them as
  `application/octet-stream` from another domain, which browsers won't show inline.
  The index keeps the release URLs for the app, which reads bytes and doesn't mind.
- The controllers database (`controllers/vendors/`) is published merged, as
  `controllers.json` at the site's root (`controllers.py build`), checked first like the
  templates. It is for the app, which will read it; the page doesn't use it.
- `make serve` builds the same site from the working tree (each template at its folder's
  version, released or not, with its zip and thumbnail, then its other released versions
  from `templates.json`, their files on GitHub) and serves it at
  `http://127.0.0.1:8766/`, to see a template as the site will show it before releasing it.
  It lists every template of `templates/`, even one `make validate` refuses (its problems
  printed; a blank thumbnail when its own can't be drawn), so that an app pointed at it can
  be tried on any template; only one that can't be read at all (`template.json` or
  `template.svg` unreadable, a symlink) or whose folder name isn't an id is left out. The GitHub page shows only what
  `templates.json` indexes.

## Pushing from the app

The app pushes a template the user edits into a local clone, through an upload API on
`make serve`'s server (`template_index.py serve`, same port): edit in the app, push, review
with `git diff`, commit and release as usual. Neither side runs git.

- `GET /api/upload` answers `{"format": 1, "published": "<url>", "templates": [ids]}`: that
  pushes are accepted, the index this working tree is published as (`--published`, the
  Makefile's `PUBLISHED`), which the app matches with the repository a template was
  installed from, and the ids `templates/` has.
- `PUT /api/upload/<id>`, body: the zip as the app exports it (its files in one top folder,
  whatever its name). `scripts/template_upload.py` writes only `template.json`,
  `template.svg` and the reference `template.json` names into `templates/<id>/`, never
  `thumbnail.jpg`, `README.md`, nor the app's `imported.json` and `source.json`; the rest
  of the zip is listed as `ignored`. A zip with an absolute path, a `..` or a symlink is
  refused. An existing template is replaced: its `README.md` and other files stay, a
  reference no longer named is removed (one still named but not in the zip stays), uncommitted changes are overwritten, and the name
  in its `template.json` stays the repository's (a push is an update). The folder is built
  beside the old one, checked, then swapped in, so a failed push leaves it as it was.
- The answer: `{"id", "created", "problems" (what `make validate` will say: written
  anyway, as the preview lists templates with problems), "warnings" (a released version
  changed without a new one, or without its tag to compare with), "ignored"}`, or `{"error": "..."}` with 400 (bad id, zip that can't be read,
  `template.json` or `template.svg`, or no `Content-Length`), 403 (a request a web page could
  send), 404 (no such API), 405 (a PUT outside `/api/`), 413 (over 256 MiB, as the app's import)
  or 500 (anything else that failed while writing).
- After each push the page is built again (`preview` and `controllers.json`) beside the
  served folder and swapped in before the answer; the released versions' thumbnails are
  copied from the served folder rather than downloaded again, and one that is missing is
  tried only once. Pushes are written and built
  one at a time.
- A web page must not be able to write into the repository through a server on 127.0.0.1:
  a request carrying an `Origin` header, a `Host` other than `127.0.0.1:<port>` or
  `localhost:<port>` (DNS rebinding), or a PUT that isn't `Content-Type: application/zip`
  is refused with 403. A browser can't send such a PUT cross-site without a CORS preflight,
  which the server never allows.

## Submissions

1. **Now: pull requests.** Anyone adds or changes a template's folder by pull request, from
   a fork (the README's "Submitting a template"); the maintainer reviews it, opens it in the
   template editor, merges it, then runs `make release`. A template's author is whoever
   submitted its first version. When a pull request changes someone else's template,
   the maintainer asks its author (the first commit of its folder gives their GitHub login)
   to review it, and waits a week for an answer before deciding. CODEOWNERS can't do this:
   GitHub only counts code owners with write access to the repository. A workflow could ask
   them, but commenting on a pull request from a fork needs `pull_request_target`, which
   GitHub blocks on public repositories unless an Actions policy allows it.
2. **Community submissions.** A "New template" issue form (`.github/ISSUE_TEMPLATE/`)
   asks for the vendor, name, version and license agreement, with the zip attached. The
   app's **Submit template...** opens it prefilled from URL parameters. An Action
   (`submission.yml`) downloads the attachment, runs the same checks as CI, and either
   comments with the problems or opens a pull request that adds the folder. The
   maintainer reviews and merges it, then tags it.
3. **Later, if submissions grow:** the app opens the pull request itself after a GitHub
   login (see the app's design). The repository then needs nothing new: the pull request
   goes through the same CI.

Anyone can host a repository of their own with this layout. This repository can be marked
as a GitHub template repository, so creating one is a single click, and users add its
`templates.json` address in the app.

## Licenses and trademarks

- One license for every template (`LICENSE`, CC BY-NC-SA 4.0), not one per template: the
  issue form asks submitters to agree to it, and the explorer states it once. No
  commercial use: neither the templates nor artwork made with them may be sold. Changed
  templates must be shared under the same license. Since the measurements of a product are
  facts, the drawings are what is licensed. Who made a template is in its folder's Git
  history, not in the index: the credit the license asks for is "Artwork Creator templates
  contributors", with a link to the repository.
- The code (`scripts/`, `tests/`, `site/`, the Makefile) is under the app's license,
  PolyForm Noncommercial 1.0.0 (`LICENSE-CODE`).
- Vendor and product names only describe what a template fits. The README says the
  repository is not affiliated with any vendor, and a vendor's request to remove a
  template is honored.

## Setup

1. ~~Layout, `template_index.py`, `Makefile`, and the CI, release and Pages workflows.~~ Done.
2. Enable Pages (Settings > Pages > Source: GitHub Actions) and release immutability
   (Settings > General > Releases).
3. First release: `cosmox-t16-1.0`, the Cosmox T16 moved from the app (its version reset
   to 1.0). Check that the Pages URL serves `templates.json`.
4. The submission form and Action.

## Open questions

- **Ids vs. older folder names.** Installing `cosmox-t16` creates a folder of that name,
  while app versions that shipped the T16 named it `cosmox - T16` (projects made with it
  name that folder, and a user may have a copy installed). The app's import matches by
  vendor and name, as it already does to offer Replace; whether a project naming
  `cosmox - T16` should find `cosmox-t16` is still to decide.
