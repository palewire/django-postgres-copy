# Agent Guide

This repository is the `django-postgres-copy` library, which imports and exports
delimited data with PostgreSQL's `COPY` command through a Django model manager.
It follows the conventions of
[palewire/python-open-source-template](https://github.com/palewire/python-open-source-template).
Read this file before changing anything.

## Repository Structure

- `postgres_copy/`: The library. It uses a flat layout (not `src/`).
- `tests/`: Tests. They need a PostgreSQL server.
- `docs/`: Sphinx documentation source.
- `pyproject.toml`: Package metadata and tool configuration.
- `.github/workflows/`: Continuous integration, documentation, and release workflows.
- `Makefile`: Common development and verification commands.

## Project Setup

Install the development tools, the documentation tools, and the psycopg 3 driver
with `make bootstrap`. The library works with psycopg 3 (preferred when it is
installed) or psycopg 2. Test against the other driver with
`make install-test DRIVER=psycopg2`.

### Run PostgreSQL for the tests

The tests need a PostgreSQL server where the test user may create databases.
They read `PG_HOST` (default `localhost`), `PG_PORT` (default `5432`), and
`PG_USER` (default `postgres`). Set a password with the usual `PGPASSWORD`
variable. For example:

```sh
PG_HOST=127.0.0.1 PG_PORT=5432 make test
```

Test against a specific Django release with `make test DJANGO="Django~=5.2.0"`.
Supported versions are Python 3.11 to 3.15 (3.15 with Django 6.1
only), Django 5.2, 6.0, and 6.1, and PostgreSQL 18 and 19.

## Documentation

Document the public behavior in the Sphinx source under `docs/`. Update it with
every user-facing API or behavior change, and build it with `make docs-check`.
The documentation workflow builds the site on pushes and pull requests, checks
links weekly, and deploys only its reviewed build artifact. To publish, protect
the `docs-production` environment, configure an AWS OIDC role with
`DOCS_AWS_ROLE_ARN` and `DOCS_AWS_REGION`, and set the `DOCS_DEPLOY_ENABLED`
repository variable to `true`.

## Development Workflow

Install dependencies with:

```sh
make bootstrap
```

The bootstrap uses Git metadata to identify the primary checkout. In a linked
worktree, it can share the primary checkout's ignored `.env` and creates an
ignored `.env.worktree` with a stable `WORKTREE_ID`. Applications must
explicitly load dotenv files; when they do, `.env.worktree` should load after
`.env`.

Use these commands while making changes:

```sh
make check   # Fast, non-mutating lint, format, and type checks
make verify  # Full local CI suite: checks, tests, build, and docs
make test    # Run the tests (needs a PostgreSQL server, see below)
```

Use `make fix` or `make format` only when changes to source files are
intended. `make hooks` may also modify files.

### Lint and type suppressions

`make check` includes `make suppression-check`. It lists every `# noqa`,
`# ty: ignore[...]` and `# type: ignore` comment in the Python files and
compares the list with `scripts/suppression_baseline.json`. It fails when a
suppression is new, or when the baseline lists one that is gone. It never
writes the baseline.

Never add a suppression just to make a check pass. Fix the code first. If a
suppression is truly needed, name the rule and write the reason after it, for
example `# noqa: S603 - fixed argument list`.

To remove entries after cleaning up, run
`uv run python scripts/check_suppression_inventory.py --write-baseline`.
To approve a new suppression, first get a reviewer to agree. Then run
`uv run python scripts/check_suppression_inventory.py --write-baseline --allow-growth`
and commit the baseline in the same pull request, so the diff shows the new
entry.

### Agent skills

Skills are short instruction files that an assistant loads for a particular
job. They live in `.github/skills/<name>/SKILL.md`, and this template ships
two examples: `code-review` and `work-safely`. Run `make link-skills` (also part
of `make bootstrap`) to link `.claude/skills` to that folder so Claude Code
finds them. It is safe to re-run, and it refuses to replace a real
`.claude/skills` folder.

To add a skill, create `.github/skills/<name>/SKILL.md` that starts with a
front matter block holding `name` (the same as the folder name) and
`description` (what it does and when to use it), then plain-language steps.
`tests/test_skills.py` checks this layout, and the Validate agent skills
workflow runs `gh skill publish .github/skills --dry-run`, which publishes
nothing.

## Worktrees and Parallel Agents

Start new work from the remote copy of `main`. Fetch first, then branch from
`origin/main`, then set up the new worktree:

```sh
git fetch origin main
git worktree add -b my-branch ../my-repo-my-branch origin/main
cd ../my-repo-my-branch
make bootstrap
```

Never branch from local `main`. It goes stale quickly in any repository where
bots or several people merge all day, and a branch cut from it carries old code.

- Edit only the current checkout. Never modify the primary checkout or sibling
  worktrees.
- Avoid broad clean, reset, or delete operations. Do not stop services that may
  be shared with another checkout or agent.
- Do not run `git stash`, `git reset`, `git clean`, or `git checkout -- .` in a
  checkout that another session may be using. The stash list is shared by every
  worktree of a repository, so one agent stashing and popping can briefly
  remove everyone else's uncommitted edits. To set work aside, make a temporary
  WIP commit on your own branch.
- Edit files with the editor tools, not `sed -i`. On macOS, `sed -i` leaves
  backup files such as `file.py-E`. They show up as stray untracked files and
  can break packaging tests. For find-and-replace in a shell, use a tool such
  as `sd`, or a short Python script.
- Give each agent its own worktree.
- When you split work between agents, give each one a list of files it may
  change. Tell it to leave everything else alone, and to stop and report, not
  fix, anything outside its list.
- Agents that share one checkout must not commit. The coordinating session
  runs the checks and makes the commits. Agents that each have their own
  worktree commit on their own branch but do not push. The coordinating session
  brings the branches together (rebase them one on another, or cherry-pick),
  runs `make check` and the full tests on the combined result, and only then
  pushes.
- Coordinate ownership of conflict-prone files such as lockfiles, schemas,
  migrations, snapshots, and generated artifacts.
- Serialize or stack changes that update state which cannot be merged safely.
- Never hand-edit files declared as generated; use their generator.
- The tests create and drop databases named `test`, `test_alternative`, and
  `test_secondary` on the PostgreSQL server. Two worktrees pointed at the same
  server will collide, so give each worktree its own server or its own
  `PG_PORT`.

### Finish and clean up

After a pull request merges, remove its worktree and local branch.
`make prune-worktrees` lists what is safe to remove; add `ARGS=--apply` to
remove those, one question at a time. Keep only a handful of worktrees open at
once (about five), because each is a full copy with its own installed packages.
Never delete a worktree that has uncommitted or unpushed work.

Check that the built package installs and imports:

```sh
make package-check
make coverage
```

## Changelog

For user-facing behavior, compatibility, or security changes, add a concise
entry under the appropriate `Unreleased` category in `CHANGELOG.md`. Do not
add entries for internal-only changes. Maintainers move entries into versioned
release sections.

## Releases

Follow `RELEASING.md` for the full checklist. The routine order is: merge the
approved release PR, confirm the exact version tag resolves to its merge
commit, obtain explicit approval for the tag-triggered package publication,
then create a public GitHub Release from that existing tag with concise
changelog-based notes. Verify that the release is neither a draft nor a
prerelease and that its tag still resolves to the expected commit. Agents may
prepare release notes and validate a release, but must not create tags,
releases, documentation deployments, or package publications without explicit
human approval.

## Change Guidelines

- Keep production code, tests, package configuration, and documentation aligned.
- Add tests for new library behavior under `tests/`.
- Write Google-style docstrings for every function, including private ones.
  Ruff checks the style and requires `Returns` and `Raises` sections when the
  code returns or raises. Also list every argument under `Args`.
- Use the configured Ruff and ty checks; do not introduce duplicate tooling
  without a project need.
- Do not commit generated build output, virtual environments, `.env` files,
  `.env.worktree`, or credentials.

## Project Overview

This document provides a comprehensive overview of the `django-postgres-copy` repository, explaining its purpose, architecture, and how to use it effectively.

### Repository Overview

`django-postgres-copy` is a Django package that provides a simple interface for using PostgreSQL's `COPY` command to efficiently import and export data between CSV files and Django models. The `COPY` command is significantly faster than using Django's ORM for bulk operations, especially for large datasets.

### Motivation

The creators of this library are data journalists who frequently download, clean, and analyze new data. This involves writing many data loaders. Traditionally, this was done by looping through each row and saving it to the database using Django's ORM `create` method:

```python
import csv
from myapp.models import MyModel

data = csv.DictReader(open("./data.csv"))
for row in data:
    MyModel.objects.create(name=row["NAME"], number=row["NUMBER"])
```

This approach works but is inefficient for large files because Django executes a database query for each row, which can take a long time to complete.

PostgreSQL's built-in `COPY` command can import and export data with a single query, making it much faster. This package makes using `COPY` as easy as any other database operation in Django.

### Key Components

#### 1. Core Functionality

The package provides two main operations:
- **Import from CSV**: Load data from CSV files into Django models
- **Export to CSV**: Export data from Django models to CSV files

#### 2. Main Modules

- **`managers.py`**: Contains the `CopyManager` and `CopyQuerySet` classes that extend Django's standard manager and queryset with CSV import/export capabilities.
- **`copy_from.py`**: Handles importing data from CSV files to database tables using the `CopyMapping` class.
- **`copy_to.py`**: Handles exporting data from database tables to CSV files using custom SQL compilers.
- **`psycopg_compat.py`**: Provides compatibility between psycopg2 and psycopg3 database drivers for COPY operations.

#### 3. Database Driver Compatibility

The package supports both psycopg2 and psycopg3 database drivers through a compatibility layer in `psycopg_compat.py`. This allows users to migrate to the newer driver at their own pace while maintaining the same API.

### Architecture

#### CopyManager and CopyQuerySet

The `CopyManager` is a custom Django model manager that extends the standard manager with CSV import/export capabilities. It uses the `CopyQuerySet` class, which adds the `from_csv` and `to_csv` methods to Django's standard queryset.

```python
# Usage example
from postgres_copy import CopyManager


class MyModel(models.Model):
    name = models.CharField(max_length=100)
    objects = CopyManager()  # Use the custom manager
```

#### CopyMapping

The `CopyMapping` class handles the process of mapping CSV columns to Django model fields and loading the data into the database. It uses a four-step process:

1. **Create**: Create a temporary table with the same structure as the CSV file
2. **Copy**: Copy data from the CSV file into the temporary table
3. **Insert**: Insert data from the temporary table into the Django model's table
4. **Drop**: Drop the temporary table

This approach allows for efficient data loading and validation before committing to the actual database table.

#### Database Driver Compatibility

The `psycopg_compat.py` module provides a compatibility layer between psycopg2 and psycopg3 database drivers. It automatically detects which driver is available and provides appropriate implementations of `copy_to` and `copy_from` functions.

The main differences between the drivers that this module handles:
1. psycopg2 uses `copy_expert` method which takes an SQL string with parameters already inlined
2. psycopg3 uses a `copy` method that returns a context manager and accepts parameters separately
3. psycopg3 handles encoding differently, requiring explicit decoding for text destinations

### Usage Examples

#### Importing Data from CSV

```python
# Basic import
MyModel.objects.from_csv(
    "path/to/file.csv",
    mapping={"name": "NAME_COLUMN", "number": "NUMBER_COLUMN", "date": "DATE_COLUMN"},
)

# With custom options
MyModel.objects.from_csv(
    "path/to/file.csv",
    mapping={"name": "NAME", "number": "NUMBER"},
    delimiter=";",
    null="NULL",
    encoding="utf-8",
)

# If CSV headers match model fields, mapping is optional
MyModel.objects.from_csv("path/to/file.csv")
```

##### Import Method Parameters

The `from_csv` method accepts the following parameters:

- `csv_path_or_obj`: The path to the CSV file or a Python file object
- `mapping`: (Optional) Dictionary mapping model fields to CSV headers
- `drop_constraints`: (Default: True) Whether to drop constraints during import
- `drop_indexes`: (Default: True) Whether to drop indexes during import
- `using`: Database to use for import
- `delimiter`: (Default: ',') Character separating values in the CSV
- `quote_character`: Character used for quoting
- `null`: String representing NULL values
- `force_not_null`: List of columns that should ignore NULL string matches
- `force_null`: List of columns that should convert empty quoted strings to NULL
- `encoding`: Character encoding of the CSV
- `ignore_conflicts`: (Default: False) Whether to ignore constraint violations
- `static_mapping`: Dictionary of static values to set for each row
- `temp_table_name`: Name for the temporary table used during import

#### Exporting Data to CSV

```python
# Basic export
MyModel.objects.to_csv("path/to/output.csv")

# With filtering and custom options
MyModel.objects.filter(active=True).to_csv(
    "path/to/output.csv",
    "name",
    "number",  # Only export these fields
    delimiter=";",
    header=True,
    quote='"',
)

# Export to string (no file path provided)
csv_data = MyModel.objects.to_csv()

# Export with annotations
MyModel.objects.annotate(name_count=Count("name")).to_csv("path/to/output.csv")
```

##### Export Method Parameters

The `to_csv` method accepts the following parameters:

- `csv_path`: Path to output file or file-like object (optional - returns string if not provided)
- `*fields`: Field names to include in the export (all fields by default)
- `delimiter`: (Default: ',') Character to use as delimiter
- `header`: (Default: True) Whether to include header row
- `null`: String to use for NULL values
- `encoding`: Character encoding for the output file
- `escape`: Escape character to use
- `quote`: Quote character to use
- `force_quote`: Fields to force quote (field name, list of fields, True, or "*")

#### Advanced Features

##### Static Mapping

You can provide static values for fields that don't exist in the CSV:

```python
MyModel.objects.from_csv(
    "path/to/file.csv",
    mapping={"name": "NAME", "number": "NUMBER"},
    static_mapping={"created_by": "import_script"},
)
```

##### Custom Field Processing

You can customize how fields are processed during import by defining a `copy_template` attribute on your model fields:

```python
class MyIntegerField(models.IntegerField):
    copy_template = """
        CASE
            WHEN "%(name)s" = 'x' THEN null
            ELSE "%(name)s"::int
        END
    """
```

Or by defining a method on your model:

```python
class MyModel(models.Model):
    name = models.CharField(max_length=100)

    def copy_name_template(self):
        return 'upper("%(name)s")'
```

A common use case is transforming date formats:

```python
def copy_mydatefield_template(self):
    return """
        CASE
            WHEN "%(name)s" = '' THEN NULL
            ELSE to_date("%(name)s", 'MM/DD/YYYY') /* The source CSV's date pattern */
        END
    """
```

It's important to handle empty strings by converting them to NULL in date fields to avoid "year out of range" errors.

##### Hooks

You can extend the `CopyMapping` class to add custom behavior at different stages of the import process:

```python
class CustomCopyMapping(CopyMapping):
    def pre_copy(self, cursor):
        # Run before copying data
        pass

    def post_copy(self, cursor):
        # Run after copying data
        pass

    def pre_insert(self, cursor):
        # Run before inserting data
        pass

    def post_insert(self, cursor):
        # Run after inserting data
        pass
```

#### Working with Related Models

When exporting data, you can include fields from related models using Django's double underscore notation:

```python
# Models
class Hometown(models.Model):
    name = models.CharField(max_length=500)
    objects = CopyManager()


class Person(models.Model):
    name = models.CharField(max_length=500)
    number = models.IntegerField()
    hometown = models.ForeignKey(Hometown, on_delete=models.CASCADE)
    objects = CopyManager()


# Export with related fields
Person.objects.to_csv("path/to/export.csv", "name", "number", "hometown__name")
```

### Performance Considerations

- The package temporarily drops constraints and indexes during import to improve performance
- For large imports, it's recommended to run the import outside of a transaction block
- The package uses PostgreSQL's `COPY` command which is much faster than Django's ORM for bulk operations
- Importing data happens in a four-step process (create temp table, copy data, insert into model table, drop temp table)

### Testing

The package includes comprehensive tests for all functionality, including:
- Basic import/export operations
- Custom field processing
- Error handling
- Multi-database support
- psycopg2 and psycopg3 compatibility

### Limitations

- Only works with PostgreSQL databases
- Requires direct file access (for file-based imports)
- May not handle very complex data transformations without custom field processing

### License

The package is released under the MIT License.

### Resources

- Documentation: [palewi.re/docs/django-postgres-copy/](https://palewi.re/docs/django-postgres-copy/)
- Issues: [github.com/palewire/django-postgres-copy/issues](https://github.com/palewire/django-postgres-copy/issues)
- Packaging: [pypi.python.org/pypi/django-postgres-copy](https://pypi.python.org/pypi/django-postgres-copy)
- Testing: [github.com/palewire/django-postgres-copy/actions](https://github.com/palewire/django-postgres-copy/actions/workflows/continuous-deployment.yaml)
