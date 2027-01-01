# django-postgres-copy

Quickly import and export delimited data with Django support for PostgreSQL's `COPY` command.

```python
from myapp.models import MyModel

MyModel.objects.from_csv("./data.csv")
MyModel.objects.to_csv("./export.csv")

# Add new rows and update existing ones
MyModel.objects.from_csv(
    "./data.csv",
    update_conflicts=True,
    unique_fields=["email"],
    update_fields=["name"],
)
```

Install it with a database driver, either psycopg 3 or psycopg 2.

```sh
pip install "django-postgres-copy[psycopg]"
```

Supports Python 3.11 to 3.15 and Django 5.2 to 6.1. Python 3.15 needs Django 6.1.

## Links

- Documentation: [palewi.re/docs/django-postgres-copy/](https://palewi.re/docs/django-postgres-copy/)
- Issues: [github.com/palewire/django-postgres-copy/issues](https://github.com/palewire/django-postgres-copy/issues)
- Packaging: [pypi.org/project/django-postgres-copy](https://pypi.org/project/django-postgres-copy/)
- Testing: [github.com/palewire/django-postgres-copy/actions](https://github.com/palewire/django-postgres-copy/actions/workflows/continuous-deployment.yaml)

## Contributing

Fork and clone the repository, then set up a development environment:

```sh
make bootstrap
```

Run the fast checks with `make check` and the full local suite with `make verify`. The tests need a PostgreSQL server; see [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) for details.
