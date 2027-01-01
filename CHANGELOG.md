# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [3.0.0] - 2027-01-01

**Breaking:** `from_csv` no longer drops constraints and indexes by default.
If you fill empty or nearly empty tables, loads will be slower until you pass
`drop_constraints=True, drop_indexes=True`. See "Speeding up large loads" in
the documentation.

### Added

- Document loading GeoDjango geometry fields, and test them on PostGIS.
- `from_csv` can update rows that already exist, with `update_conflicts`,
  `unique_fields` and `update_fields` as in Django's `bulk_create`, plus
  `ignore_unchanged`.

### Fixed

- With psycopg 2, `to_csv` now writes GeoDjango geometry in a form that can
  be loaded again.
- `drop_indexes=True` now also drops and rebuilds the indexes in `Meta.indexes`.
- `from_csv` called after `using()` or `db_manager()` now loads into that
  database. Before, the rows went to the default database. The `using`
  argument still takes priority.

### Changed

- `from_csv` leaves constraints and indexes in place unless you ask to drop
  them. A load now works inside a transaction block by default.

## [2.10.1] - 2027-01-01

### Fixed

- With psycopg 2, `to_csv` on a filtered query now handles any text. Before,
  filtering on a value such as "björn" exported no rows without an error, and
  values outside Latin-1 raised `UnicodeEncodeError`.

## [2.10.0] - 2027-01-01

### Security

- Fix SQL injection through the column headers of an imported CSV file, and
  through the options of `from_csv` and `to_csv`. Upgrade if you load files
  from people you do not trust, or pass their input as options.

### Fixed

- Loading from a stream that cannot rewind, such as a network response, no
  longer skips the first row.
- An empty file now raises a `ValueError` that says so.
- A byte order mark at the start of a file, as Excel writes, is now ignored.
- `None` in `static_mapping` is now stored as null, not the text "None".
- `static_mapping` now works for fields with a custom `db_column`.
- `static_mapping` values containing quotes are now stored as written. Before,
  they broke the query, and untrusted values could change the SQL that ran.
- A failed `from_csv` no longer removes constraints or indexes. Before, a
  duplicate row under `unique_together` was loaded and the rule was silently
  lost. Now the error is raised and nothing changes.
- `from_csv(using=...)` now drops and restores constraints and indexes on that
  database, not the default one.

### Changed

- `from_csv` runs in one transaction, so other queries on the table wait until
  the load finishes.
- `restore_constraints` and `restore_indexes` now raise errors instead of
  skipping them.

## [2.9.0] - 2026-12-31

### Added

- Add `make` targets for checking, testing, building, and documenting the
  project, and an `AGENTS.md` guide for people and assistants.
- Test against Django 5.2, 6.0, and 6.1 on Python 3.11 to 3.15 (3.15 with
  Django 6.1 only), with both psycopg 3 and psycopg 2, on PostgreSQL 18 and 19.
- Add `psycopg` and `psycopg2` optional dependencies, so
  `pip install django-postgres-copy[psycopg]` installs a driver.

### Changed

- Fix the API reference in the documentation, which printed raw
  reStructuredText, and use the autodoc styles in sphinx-palewire-theme 0.1.11.
- Require Django 5.2 or newer and Python 3.11 or newer.
- Publish to PyPI with trusted publishing instead of an API token.
- Check types with ty instead of mypy, and lint with a stricter Ruff
  configuration.
- Narrow the errors that `CopyManager.from_csv` ignores while dropping and
  restoring constraints and indexes to database, `NotImplementedError`, and
  `ValueError` errors. Other errors now propagate.
- Replace the `CLAUDE.md` file with `AGENTS.md`.

### Removed

- Drop support for Python 3.9 and 3.10 and for Django 4.2 and 5.1.
- Remove the fallback for Django 1.11 in `to_csv`.

### Security

- Pin GitHub Actions to current releases, run them with read-only permissions,
  and add CodeQL and OpenSSF Scorecard scans.

[Unreleased]: https://github.com/palewire/django-postgres-copy/compare/3.0.0...HEAD
[3.0.0]: https://github.com/palewire/django-postgres-copy/compare/2.10.1...3.0.0
[2.10.1]: https://github.com/palewire/django-postgres-copy/compare/2.10.0...2.10.1
[2.10.0]: https://github.com/palewire/django-postgres-copy/compare/2.9.0...2.10.0
[2.9.0]: https://github.com/palewire/django-postgres-copy/compare/2.8.0...2.9.0
