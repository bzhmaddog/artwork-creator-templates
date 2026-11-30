# artwork-creator-templates

[![CI](https://github.com/bzhmaddog/artwork-creator-templates/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bzhmaddog/artwork-creator-templates/actions/workflows/ci.yml)

The official controller templates of [Artwork Creator](https://github.com/bzhmaddog/artwork-creator-app),
to browse at https://bzhmaddog.github.io/artwork-creator-templates/.

`templates.json` is the index: each template, its `latest` version, and for each version its
thumbnail and its zip, with their SHA-256 and size. Every URL points to an asset of an
immutable GitHub Release, never to `main`, so a file always matches its hash. The index is
written by the Release workflow; don't edit its `versions` by hand.

How it all works, and what is planned: [docs/design.md](docs/design.md).

## A template

A folder of `templates/` named by the template's id (lowercase letters, digits and hyphens;
it never changes once released), holding a template as the app reads it:

- `template.json`: its `name`, `vendor`, a one-line `description`, its `version` (`x.y`),
  the `page` it's made for and its `elements` (one `outline`, any number of `holes`), as
  the template editor writes it.
- `template.svg`: the drawing, each element in a group of its own.
- Optionally the template editor's reference drawing, and a `README.md` (where the
  measurements come from).

Make or edit a template in the app's template editor, which checks its geometry, then copy
its folder here. The thumbnail is drawn by the release (`scripts/thumbnail.py`); none is
added by hand.

## Releasing

1. Change `templates/<id>/`, raise its `version` in `template.json`, open a pull request,
   merge it. A released version can't change: CI refuses it.
2. `make release TEMPLATE=<id> MSG="What changed"` tags `<id>-<version>` and pushes the tag.
3. The Release workflow publishes the zip and the thumbnail on a GitHub Release, then opens
   an "Index <id>-<version>" pull request. Merging it publishes the version on the site.

## Development

```sh
make install    # .venv with Pillow, ruff and mypy (Python 3.11+), and the pre-commit hook
make check      # validate, lint, test: what CI runs
make coverage   # the tests with coverage, into coverage/ (what SonarQube Cloud gets)
make serve      # the site with the working tree's templates, at http://127.0.0.1:8766/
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
