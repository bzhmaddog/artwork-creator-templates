# Controllers database

Arcade sticks and leverless controllers, by vendor, for the app. The site publishes them
merged into one file, `https://bzhmaddog.github.io/artwork-creator-templates/controllers.json` (the Pages
workflow, on each push to `main` that changes this folder).

## Layout

```
vendors/<vendor id>.json          one file per vendor: edit these
schema/vendor.schema.json         the JSON Schema every vendor file must pass
schema/controllers.schema.json    the JSON Schema of the published file (controllers.json)
```

`scripts/controllers.py` checks, formats and merges them (standard library only):

```sh
make fmt        # sorts each file's models by id and rewrites it in the canonical format
make validate   # checks it, with the templates (CI and the pre-commit hook do too)
make serve      # the site, with its controllers.json, at http://127.0.0.1:8766/
```

The published file is `{"format": 1, "generated": "<date>", "vendors": [<each vendor file>]}`,
vendors in file name order. `schema/controllers.schema.json` describes it (each vendor by
`vendor.schema.json`): it is what the app and the site read, and the build writes it only
once it passes.

## Rules

- **IDs are permanent.** Model id = `<vendor id>-<model slug>`. If a model is renamed, change
  `name`, never `id`.
- **New vendor**: a new file `vendors/<id>.json`; the file name must equal the vendor `id`.
- **Platforms** come from the fixed list in the schema. Add a new value there first if
  needed (a new console, say).
- **Sources**: add at least one URL when you add or change facts, and set `last_checked` to
  today's date. `last_checked` without `sources` is rejected.
- `year: null` means "not confirmed", not "unknown forever": fill it once a source
  confirms it.
- `vendors/independent.json` is a holding area for models whose maker isn't identified yet;
  move them out when known.
- **The schema** is checked by a small validator of the JSON Schema keywords it uses
  (`KEYWORDS` in `scripts/controllers.py`); a keyword outside that list is refused, so add
  it to the validator first.
