# Shortcuts for the common development tasks.
#
# There is no lock file: like CI (`pip install -e .[dev]`), the environment is an
# editable install resolved from pyproject.toml. uv only creates the venv and installs
# into it. Targets put $(VENV)/bin first on PATH, so nothing needs activating: the CLI
# tests find the `perun` executable and pre-commit finds the python3.11 it pins.
#
#   make test                        # create .venv, install .[dev] once, run pytest
#   make test PYTEST_ARGS="-x -k cli"
#   make install EXTRAS=dev,nvidia   # another set of extras (installed once per set)
#   make test VENV=.venv-313 PYTHON=3.13  # another Python, in its own venv
#
# Installs are stamped per extras set; `touch pyproject.toml` forces a reinstall.

UV ?= uv
# Lowest supported version; pre-commit's default_language_version pins python3.11.
PYTHON ?= 3.11
VENV ?= .venv
EXTRAS ?= dev
PYTEST_ARGS ?=

# VIRTUAL_ENV too: ty resolves imports from it and would otherwise pick ./.venv.
RUN = VIRTUAL_ENV="$(abspath $(VENV))" PATH="$(abspath $(VENV))/bin:$$PATH"
INSTALLED = $(VENV)/.installed-$(EXTRAS)

# ruff is not a dev dependency; run the version pinned in .pre-commit-config.yaml so
# lint/format agree with the hook. Unlike the hook (`--fix`), `lint` writes nothing.
RUFF_VERSION ?= $(shell awk '/ruff-pre-commit/ {f = 1} \
	f && /rev:/ {sub(/.*rev: *v?/, ""); print; exit}' .pre-commit-config.yaml)
RUFF = $(UV) tool run ruff@$(RUFF_VERSION)

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'
	@echo
	@$(UV) --version 2>/dev/null \
		|| echo "  uv not found -- https://docs.astral.sh/uv/getting-started/installation/"

# --- Environment -------------------------------------------------------------

$(VENV)/bin/python:
	$(UV) venv --python $(PYTHON) $(VENV)

$(VENV)/.installed-%: pyproject.toml | $(VENV)/bin/python
	$(UV) pip install --python $(VENV)/bin/python -e ".[$*]"
	@touch $@

.PHONY: venv
venv: $(VENV)/bin/python ## Create the venv (Python PYTHON, default 3.11)

.PHONY: install
install: $(INSTALLED) ## Editable install with the EXTRAS extras (default dev)

# --- Tests -------------------------------------------------------------------

.PHONY: test
test: $(INSTALLED) ## Run the test suite
	$(RUN) pytest $(PYTEST_ARGS)

.PHONY: coverage
coverage: $(INSTALLED) ## Run the test suite under coverage and print a report
	$(RUN) coverage run
	$(RUN) coverage report

.PHONY: smoke
smoke: $(INSTALLED) ## Run the CLI smoke checks CI runs before the tests
	$(RUN) perun
	$(RUN) perun sensors

# --- Lint, format, types -----------------------------------------------------

.PHONY: lint
lint: ## Check lint and formatting without writing anything
	$(RUFF) check .
	$(RUFF) format --check .

.PHONY: format
format: ## Apply ruff's autofixes and formatting in place
	$(RUFF) check . --fix
	$(RUFF) format .

.PHONY: typecheck
typecheck: $(INSTALLED) ## Run ty over the perun package
	$(RUN) ty check

.PHONY: docstrings
docstrings: $(INSTALLED) ## Validate the perun/ docstrings with numpydoc
	$(RUN) numpydoc lint $$(find perun -name '*.py')

.PHONY: qa
qa: lint typecheck docstrings ## Every read-only quality check

.PHONY: pre-commit
pre-commit: $(INSTALLED) ## Run the full pre-commit hook set over all files
	$(RUN) pre-commit run --all-files

# --- Docs and release --------------------------------------------------------

.PHONY: docs
docs: $(VENV)/.installed-docs ## Build the Sphinx HTML docs into docs/_build/html
	$(MAKE) -C docs html SPHINXBUILD="$(abspath $(VENV))/bin/sphinx-build"

.PHONY: build
build: $(INSTALLED) ## Build the sdist and wheel into dist/
	$(RUN) python -m build

# --- Housekeeping ------------------------------------------------------------

.PHONY: hooks
hooks: $(INSTALLED) ## Install the git hooks (pre-commit and commit-msg)
	$(RUN) pre-commit install --install-hooks -t pre-commit -t commit-msg

.PHONY: clean
clean: ## Remove caches and build artefacts (leaves the venv alone)
	rm -rf build dist *.egg-info .pytest_cache .ruff_cache docs/_build docs/autoapi
	rm -rf .coverage .coverage.* coverage.xml
	find . -path ./$(VENV) -prune -o -name '__pycache__' -type d -prune -exec rm -rf {} +

.PHONY: distclean
distclean: clean ## Also remove the venv
	rm -rf $(VENV)
