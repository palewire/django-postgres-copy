# Contributing

Clone the repository. Move into the directory on your terminal.

Prepare the checkout and install dependencies for development.

```sh
make bootstrap
```

The command can be run in either the primary checkout or a linked worktree.
See the [README](README.md) for its environment-file behavior.

Install pre-commit to run a battery of automatic quick fixes against your work.

```sh
uv run pre-commit install
```

Run the fast, non-mutating checks.

```sh
make check
```

Run the complete local verification suite before opening a pull request.

```sh
make verify
```

The tests need a PostgreSQL server. Set `PG_HOST`, `PG_PORT`, and `PG_USER` if
yours is not at `localhost:5432` with the `postgres` user. See
[AGENTS.md](AGENTS.md) for the details, including how to test against psycopg 2
and each supported Django release.

Follow the [release checklist](RELEASING.md) when preparing a release.

## Type checking with ty

`uv.lock` pins the ty version. The pre-commit hook runs the copy
installed by uv, so the lockfile is the only place the version lives. Run the
check with `make type-check`. Version 1.0 is stricter than the 0.0.x releases,
so you may meet these reports:

- Rule names in `[tool.ty.rules]` must exist. ty warns about a name it does not
  know, so fix the spelling or delete the line.
- Remove any `# ty: ignore[...]` comment that is no longer needed. The
  `unused-ignore-comment` rule reports them.
- A function decorated with `@contextmanager` should be annotated as
  returning `Generator[...]` from `collections.abc`, not `Iterator[...]`.
- A subclass should not change the type of a variable it inherits from its
  parent class.
- A `dict[str, object]` of extra keyword arguments passed on with `**` to a typed
  call is rejected. Annotate it as `dict[str, Any]` instead.
- The `ty_extensions` helpers `is_subtype_of` and `TypeOf` no longer exist.
  Write plain typed function calls in tests instead.
