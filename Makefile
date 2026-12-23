# Checks the templates and the index, and serves the browsing page locally.
#
# Prerequisites: python3 3.11+ (make install adds the rest, in .venv).
#
# Common targets:
#   make install      a .venv with requirements-dev.txt (Pillow, ruff, mypy)
#   make check        everything CI checks: validate, lint, test
#   make validate     fetch the release tags, then check every template and templates.json,
#                     the controllers database (controllers/), and that the scripts compile
#   make lint         ruff, ruff format --check, mypy
#   make test         the scripts' tests (tests/)
#   make coverage     the tests with coverage: coverage/python.xml (for SonarQube Cloud) and
#                     coverage/html/
#   make fmt          format the Python code, sort and format the controllers database
#   make thumbnail TEMPLATE=cosmox-t16
#                     draw a template's thumbnail into dist/, as a release does
#   make serve        the browsing page of the working tree's templates, released or not,
#                     at http://127.0.0.1:8766/ (SERVE_PORT). The app pushes templates to it
#                     (its upload API: GET /api/upload says it takes them and that the working
#                     tree is a copy of PUBLISHED; PUT /api/upload/<id> writes a zip into
#                     templates/<id>/ and builds the page again)
#   make tag TEMPLATE=cosmox-t16 MSG="First release"
#                     tag the template's current version for release (pushing it releases)
#   make release TEMPLATE=cosmox-t16 MSG="First release"
#                     make tag, then push the tag: releases it
#   make sync-details copy the released templates' name, vendor, model, description and
#                     verified from template.json into templates.json (no new version)
#   make mark-verified TEMPLATE=cosmox-t16 [VERSION=1.2] [UNDO=1]
#                     mark a released version (the latest by default) verified in
#                     templates.json: printed and checked on the controller
#   make hooks        validate the staged templates before each git commit (make install
#                     does it)
#   make lock         regenerate requirements-dev.txt (hash-locked) from requirements-dev.in

# .venv's Python when there is one (make install makes it), which has Pillow and the tools.
PYTHON  ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
INDEX   := $(PYTHON) scripts/template_index.py
CONTROLLERS := $(PYTHON) scripts/controllers.py
RUFF    ?= $(PYTHON) -m ruff
COVERAGE ?= $(PYTHON) -m coverage
MYPY    ?= $(PYTHON) -m mypy
BOOTSTRAP_PYTHON ?= python3
SERVE_PORT ?= 8766
# The index this repository is published as, which make serve tells the app pushing to it.
PUBLISHED ?= https://bzhmaddog.github.io/artwork-creator-templates/templates.json
PREVIEW := _site

.PHONY: install hooks lock check validate fetch-tags lint test coverage fmt thumbnail serve tag release mark-verified sync-details clean

install:
	@$(BOOTSTRAP_PYTHON) -c 'import sys; sys.exit(sys.version_info < (3, 11))' || \
	  { echo "Python 3.11+ is needed ($(BOOTSTRAP_PYTHON) is older)"; exit 1; }
	test -x .venv/bin/python || $(BOOTSTRAP_PYTHON) -m venv .venv
	.venv/bin/python -m pip install -q --require-hashes --only-binary ':all:' -r requirements-dev.txt
	$(MAKE) --no-print-directory hooks

# Git hooks are versioned in .githooks/; this points the local clone at them.
hooks:
	git config core.hooksPath .githooks

# requirements-dev.txt from requirements-dev.in: every dependency pinned, with its hashes
# (pip-tools, in its own venv in .tools/).
lock:
	test -x .tools/pip-tools/bin/pip-compile || \
	  { $(BOOTSTRAP_PYTHON) -m venv .tools/pip-tools && .tools/pip-tools/bin/pip install -q pip-tools; }
	CUSTOM_COMPILE_COMMAND="make lock" .tools/pip-tools/bin/pip-compile -q --generate-hashes \
	  --allow-unsafe --strip-extras -o requirements-dev.txt requirements-dev.in

check: validate lint test

# The release tags, which validate compares each released template with: without them, a
# released template changed without a new version goes unnoticed. Offline, the tags already
# here are used, with a warning.
fetch-tags:
	@git fetch --tags --quiet origin || echo "warning: couldn't fetch the tags from origin; validate uses the local ones"

validate: fetch-tags
	$(INDEX) validate
	$(CONTROLLERS) validate
	$(PYTHON) -m py_compile scripts/*.py tests/*.py

lint:
	$(RUFF) check .
	$(RUFF) format --check .
	$(MYPY)

test:
	$(PYTHON) -m unittest discover -s tests -t .

# Settings in .coveragerc. The report comes last, so the files are written even if it fails.
coverage:
	$(COVERAGE) erase
	$(COVERAGE) run -m unittest discover -s tests -t .
	$(COVERAGE) combine -q
	$(COVERAGE) html
	$(COVERAGE) xml
	$(COVERAGE) report

fmt:
	$(RUFF) check --fix .
	$(RUFF) format .
	$(CONTROLLERS) fix

thumbnail:
	@test -n "$(TEMPLATE)" || { echo 'usage: make thumbnail TEMPLATE=<folder in templates/>'; exit 1; }
	@mkdir -p dist
	$(PYTHON) scripts/thumbnail.py templates/$(TEMPLATE) dist/$(TEMPLATE).jpg

serve:
	$(INDEX) preview $(PREVIEW)
	$(CONTROLLERS) build $(PREVIEW)/controllers.json
	$(INDEX) serve $(PREVIEW) --port $(SERVE_PORT) --published $(PUBLISHED)

# An annotated tag <template>-<version>; its message becomes the version's "changes" in
# templates.json. Validated first, as the Release workflow does.
tag:
	@test -n "$(TEMPLATE)" || { echo 'usage: make tag TEMPLATE=<folder in templates/> MSG="<changes>"'; exit 1; }
	@test -n "$(MSG)" || { echo 'MSG="<changes>" is needed: it becomes the version'"'"'s changes'; exit 1; }
	@test -z "$$(git status --porcelain -- templates/$(TEMPLATE))" || { echo 'templates/$(TEMPLATE) has uncommitted changes: commit them first, the tag is made on HEAD'; exit 1; }
	@git fetch --tags --quiet origin || { echo "Couldn't fetch the tags from origin: they are needed to tag"; exit 1; }
	@$(INDEX) validate
	@version=$$($(INDEX) version $(TEMPLATE)) && tag="$(TEMPLATE)-$$version" && \
	  $(INDEX) resolve "$$tag" >/dev/null && \
	  git tag -a "$$tag" -m "$(MSG)" && \
	  echo "Tagged $$tag. Release it with: git push origin $$tag"

# make tag, then push that tag on its own, which starts the Release workflow. One tag per
# push: GitHub starts no workflow for a push of more than three tags.
release: tag
	git push origin "$(TEMPLATE)-$$($(INDEX) version $(TEMPLATE))"

# The details of the released templates (template.json's name, vendor, model and
# description, and verified) copied into templates.json: they change without a new version.
sync-details:
	$(INDEX) sync-details

# "verified": true on a released version in templates.json (printed and checked on the
# controller); UNDO=1 removes it. Commit the change in a pull request, as any other.
mark-verified:
	@test -n "$(TEMPLATE)" || { echo 'usage: make mark-verified TEMPLATE=<id> [VERSION=<x.y>] [UNDO=1]'; exit 1; }
	$(INDEX) mark-verified $(TEMPLATE) $(if $(VERSION),--version $(VERSION)) $(if $(filter 1 yes true,$(UNDO)),--undo)

clean:
	rm -rf $(PREVIEW) dist coverage
