# retry-scheduler-service

Retry Scheduler service that accepts jobs, retries failed downstream requests with backoff, and tracks their state over time.

## Project structure

The `src/` directory is organized into `config`, `enums`, `exceptions`,
`models`, `repositories`, `routers`, `schemas`, `services`, `worker`, and
`database`. The root `migrations/` and `tests/` directories are reserved for
database migrations and tests. Empty directories contain `.gitkeep` files so
Git can track them.

The service behavior and its choice of API, database, and worker technology are
not implemented yet.

## Development setup

Requires Python 3.10 or later.

```bash
python -m venv .venv
```

Activate the virtual environment with `source .venv/bin/activate` on macOS/Linux
or `.venv\Scripts\activate` in the Windows command prompt, then install the
package:

```bash
python -m pip install -e .
```
