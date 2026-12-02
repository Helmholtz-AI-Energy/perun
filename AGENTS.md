# perun

Energy monitoring for Python applications, from a laptop to MPI jobs on HPC clusters. Two entry points:
the `perun` CLI (`perun.api.cli:cli`) and the `@perun.monitor` decorator (`perun.api.decorator`).

## Commands

Use the Makefile (`make help` lists all targets). It needs uv, which creates `.venv` with Python 3.11 and
installs `.[dev]` in editable mode. There is no lock file; CI uses `pip install -e .[dev]` on Python 3.11-3.14.

```bash
make install      # create .venv, install .[dev] (once; `touch pyproject.toml` forces a reinstall)
make test         # pytest; PYTEST_ARGS="-x -k cli" passes arguments through
make smoke        # `perun` and `perun sensors`, as CI runs them
make qa           # lint (ruff, read-only) + typecheck (ty) + docstrings (numpydoc on perun/)
make format       # apply ruff fixes and formatting
make pre-commit   # every hook over all files
make docs         # Sphinx HTML into docs/_build/html (installs the docs extra)
```

- Make targets put `$(VENV)/bin` first on PATH and set `VIRTUAL_ENV`. Without that, the CLI tests fail with
  `FileNotFoundError: 'perun'`, pre-commit can't find the `python3.11` it pins, and ty checks against the wrong env.
- `make lint` and `make format` run the ruff version pinned in `.pre-commit-config.yaml` via `uv tool run`; ruff is
  not a dev dependency. Bump it there only.
- An existing `.venv` with Python < 3.11 makes `make install` fail; recreate it with `make distclean install`.
- Optional extras: `mpi` (needs a system MPI), `nvidia`, `rocm`. Tests don't need them; the backends are stubbed.

## Architecture

- `core.py`: `Perun` singleton. It owns the config, the backends and the MPI comm, and runs `monitor_application`.
- `monitoring/`: `application.py` wraps the monitored script or function; `monitor.py` starts the sampling
  subprocess (`multiprocessing`, `spawn`); `subprocess.py` is the sampling loop that builds the raw `DataNode`s.
- `backend/`: one `Backend` per sensor source (RAPL, NVML, AMD SMI, psutil, hwmon on Grace).
- `coordination.py`: groups ranks by host and assigns sensors so each device is read by only one rank.
- `comm.py`: thin wrapper over mpi4py that falls back to a single process when MPI is missing.
- `data_model/`: `DataNode` tree (`NodeType`: app, multi-run, run, node, device group, sensor), `Sensor`, `MetricType`.
- `processing.py`: turns raw sensor data into energy/power metrics and per-region statistics.
- `io/`: `export_to` / `import_from` for json, hdf5, pickle, csv (pandas), bench, and the text report.
- `configuration.py`: defaults, overridden by `~/.config/perun.ini`, then `./.perun.ini`, then CLI arguments.

## Conventions

- Conventional commits, checked by commitizen in the commit-msg hook. python-semantic-release cuts releases from
  them: `feat` gives a minor release, `fix`/`perf` a patch, and `chore`/`ci`/`docs`/`refactor` no release.
- PEP8 naming is enforced (ruff `N`, `W`). Public API needs numpy-style docstrings, validated by numpydoc on
  `perun/` only; `tests/` is exempt from ruff `D`.
- ruff excludes `docs/` and `examples/`. Update them by hand when renaming public API.

## Gotchas

- Serialized keys stay camelCase (`"deviceType"`, `"dataType"`, ...), even though the Python attributes are
  snake_case. Renaming them breaks reading existing JSON/HDF5 files.
- `comm.py` methods are snake_case (`get_rank`, `get_size`, `abort`). The calls into mpi4py keep its names
  (`Get_rank`).
- Test stubs that mirror external APIs (pynvml, amdsmi) keep the original names and carry `# noqa: N802`.
- mpi4py is optional: ty is configured with `allowed-unresolved-imports` for it. Import it lazily inside a function or
  `try` block, as `comm.py` and `logging.py` do, never at module level.
