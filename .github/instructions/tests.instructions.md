---
applyTo: "tests/**/*.py"
---

# Python tests

- Run tests with `make test`, or `make test-serial` when debugging.
- Mock outside services such as web APIs, cloud storage, browsers, and email.
  Tests must never publish or send anything real.
- The library tests need a PostgreSQL server. Point them at it with the
  `PG_HOST`, `PG_PORT`, and `PG_USER` environment variables (defaults:
  `localhost`, `5432`, `postgres`).
- Strict markers are on, so a marker must be declared in `pyproject.toml`.
- Cover empty, missing, duplicated, and boundary input, not just the usual case.
- Keep strict markers and the 60 second timeout in `pyproject.toml`, and keep
  the coverage threshold (`COVERAGE_FAIL_UNDER` in the `Makefile`). Fix failing
  tests rather than weakening that configuration.
