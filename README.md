# artwork-creator-templates

[![CI](https://github.com/bzhmaddog/artwork-creator-templates/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bzhmaddog/artwork-creator-templates/actions/workflows/ci.yml)

The official controller templates of [Artwork Creator](https://github.com/bzhmaddog/artwork-creator-app),
to browse at https://bzhmaddog.github.io/artwork-creator-templates/.

`templates.json` is the index: each template, its `latest` version, and for each version its
thumbnail and its zip, with their SHA-256 and size. Every URL points to an asset of an
immutable GitHub Release, never to `main`, so a file always matches its hash. The index is
written by the Release workflow; don't edit its `versions` by hand (`make sync-details` and
`make mark-verified` set a version's `verified`).

How it all works, and what is planned: [docs/design.md](docs/design.md).

## A template

A folder of `templates/` named by the template's id (lowercase letters, digits and hyphens;
it never changes once released), holding a template as the app reads it:

- `template.json`: its `name`, `vendor`, optional `model` (the controller it fits, as
  `controllers/` names it), a one-line `description`, its `version` (`x.y`),
  the `page` it's made for and its `elements` (one `outline`, any number of `holes`), as
  the template editor writes it.
- `template.svg`: the drawing, each element in a group of its own.
- Optionally the template editor's reference drawing, and a `README.md` (where the
  measurements come from).

Make or edit a template in the app's template editor, which checks its geometry, then copy
its folder here. The thumbnail is drawn by the release (`scripts/thumbnail.py`); none is
added by hand.

## The controllers database

`controllers/` lists arcade sticks and leverless controllers by vendor, one JSON file per
vendor (`controllers/vendors/<id>.json`), checked against `controllers/schema/vendor.schema.json`.
The site publishes them merged, at
https://bzhmaddog.github.io/artwork-creator-templates/controllers.json. Its rules and how to
add to it: [controllers/README.md](controllers/README.md).

## Submitting a template

Anyone can submit a template, new or a fix to one already here, by pull request:

1. **Make it in the app's template editor**, which checks its geometry (an outline that
   closes, holes inside it and apart from each other), and save it as SVG (DXF templates
   aren't accepted: open them in the editor and save them). Give it a `name` (the model,
   such as "T16"), a `vendor` and a `version`: `1.0` for a new template.
2. **Check its `template.json`.** It needs a one-line `description` in English ("16-button
   arcade controller"); the template editor doesn't keep one yet, so add it by hand after
   your last save.
3. **Fork this repository** and add the template's folder as `templates/<id>/`. The id is
   lowercase letters, digits and hyphens, usually `<vendor>-<model>` (`cosmox-t16`), and
   not used by another template. The folder holds `template.json`, `template.svg`, the
   reference `template.json` names if any, and a `README.md` saying where the measurements
   come from (the controller itself, the vendor's drawing...). Nothing else: no thumbnail,
   which the release draws.
4. **Check it** (optional: CI runs the same checks on the pull request):
   `make install`, then `make check`, and `make serve` to see it as the site will show it.
5. **Open a pull request** that says what the template fits and how it was measured.
   For a first contribution, a maintainer starts CI on it.

To fix a template already here, change its folder and raise its `version` (`1.0` to `1.1`),
and say what changed in the pull request. A released version's drawing, reference and
settings never change: CI refuses a change that keeps its version. Its name, vendor, model,
description and `README.md` can change without a new version: run `make sync-details` to
copy them into `templates.json` in the same pull request.

By submitting a template you agree to publish it under the templates' license
([CC BY-NC-SA 4.0](LICENSE)), and you confirm that it is your own work. A reference drawing
or photo ships with the template: include one only if you made it or may share it.

A template's author is whoever submitted its first version (its folder's history). A pull
request that changes someone else's template should say why (a wrong measurement, a new
revision of the controller...): the maintainer asks the template's author to review it, and
waits a week for their answer before deciding.

The maintainer reviews the pull request, opens the template in the template editor, merges
it and releases it; you don't tag anything. Later, a "New template" form and the app's
**Submit template...** will let you send a template without Git.

## Releasing (maintainers)

1. Change `templates/<id>/`, raise its `version` in `template.json`, open a pull request,
   merge it. A released version's drawing, reference and settings can't change: CI refuses
   it (its name, vendor, model and description can, with `make sync-details`).
2. `make release TEMPLATE=<id> MSG="What changed"` tags `<id>-<version>` and pushes the tag.
3. The Release workflow publishes the zip and the thumbnail on a GitHub Release, then opens
   an "Index <id>-<version>" pull request. Merging it publishes the version on the site.
4. A version printed and checked on the controller is verified: `"verified": true` in
   its `template.json`, which the release copies into `templates.json` (clear it when
   raising the version of a template not printed again). For a version printed after its
   release, `make mark-verified TEMPLATE=<id>` (`VERSION=<x.y>` for another than the
   latest) marks it in `templates.json`: open a pull request with that change. The app and
   the site show it as verified.

## Development

```sh
make install    # .venv with Pillow, ruff and mypy (Python 3.11+), and the pre-commit hook
make check      # validate, lint, test: what CI runs
make coverage   # the tests with coverage, into coverage/ (what SonarQube Cloud gets)
make serve      # the site with the working tree's templates, at http://127.0.0.1:8766/;
                # the app pushes templates to it (docs/design.md, "Pushing from the app")
make fmt        # format the Python code, sort and format the controllers database
make thumbnail TEMPLATE=cosmox-t16   # draw a thumbnail into dist/
```

Vendor and product names only say what a template fits; this repository is not affiliated
with any vendor.

## License

- **The templates** (`templates/`, `templates.json`) are under
  [CC BY-NC-SA 4.0](LICENSE): no commercial use, of the templates or of artwork made with
  them. Credit "Artwork Creator templates contributors" with a link to this repository, and
  share a changed template under the same license. Submitting a template means agreeing
  to it.
- **The code** (`scripts/`, `tests/`, `site/`, the Makefile) is under the app's license,
  [PolyForm Noncommercial 1.0.0](LICENSE-CODE).
