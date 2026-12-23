# Project notes

Template repository for Artwork Creator (the app is in `../artwork-creator-app`). README.md
and docs/design.md describe everything; the rules that matter most:

- **`templates.json`**: the index, published on GitHub Pages by the Pages workflow when it
  changes on `main`. Its `versions` are written only by the Release workflow ("Index"
  pull requests); never edit them by hand.
- **A template** is a folder `templates/<id>/` (id: lowercase letters, digits, hyphens; never
  renamed once released) with `template.json` and `template.svg` as the app reads them.
  Its version is `template.json`'s, `x.y`. Changing a released template's drawing,
  reference or settings takes a new version: `make validate` compares it with its
  release's tag. Its name, vendor, model, description, `verified` and `README.md` change
  without one; `make sync-details` copies the details into `templates.json`.
- **Thumbnails** are drawn by `scripts/thumbnail.py` at release; a `thumbnail.jpg` in a
  folder is ignored. Never add images by hand.
- **The geometry** (outline closed, holes inside and apart) is checked by the app's template
  editor, not here.
- **Releasing**: `make release TEMPLATE=<id> MSG="..."` (tags and pushes; ask before running
  it). One tag per push.
- **Verified versions**: `"verified": true` (printed and checked on the controller), set by
  hand in `template.json` and copied into the version in `templates.json` by the release,
  or set there afterward by `make mark-verified`.
- **The controllers database** (`controllers/vendors/<id>.json`, one file per vendor):
  checked by `scripts/controllers.py` against `controllers/schema/vendor.schema.json`,
  published merged as `controllers.json` by the Pages workflow. Model ids are permanent;
  `make fmt` sorts and formats the files. Its rules: `controllers/README.md`.
- **The page** (`site/`): plain HTML and a classic script, no build step; values from the
  index only go through `textContent` and checked URLs. `make serve` previews it with the
  working tree's templates.
- **Pushing from the app**: `make serve` also takes templates the app pushes (`/api/upload`,
  `scripts/template_upload.py`; docs/design.md "Pushing from the app"). It writes only a
  template's own files and refuses (403) any request a web page could send: keep both so.
- **Scripts**: standard library only, except Pillow for drawing. Python 3.11+.
- **U.S. English** in code, comments and docs, as in the app.
- **Secrets**: never read `.env` or `.envrc` files, in any folder: not with a file read,
  `cat`, `grep`, `source` or any other command, not even in part. If a task needs a value
  from one, ask the user.

Before finishing, run `make check` (validate, ruff, mypy, tests); `make fmt` formats.
