"""A failed load must leave the table, its rules and its indexes as they were."""

import io

import pytest
from django.db import IntegrityError, connections

from .models import MockObject

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "other"])

MAPPING = {"name": "NAME", "number": "NUMBER"}
ONE_ROW = "NAME,NUMBER\nben,1\n"


def schema(alias: str) -> set[str]:
    """List the names of the constraints and indexes on the table.

    Args:
        alias: The database to inspect.

    Returns:
        The names.

    Examples:
        >>> schema("default")  # doctest: +SKIP
    """
    connection = connections[alias]
    with connection.cursor() as cursor:
        table = MockObject._meta.db_table
        return set(connection.introspection.get_constraints(cursor, table))


@pytest.mark.parametrize("alias", ["default", "other"])
@pytest.mark.parametrize(
    ("drop_constraints", "drop_indexes"),
    [(True, True), (True, False), (False, True)],
)
def test_duplicate_rolls_back(alias, drop_constraints, drop_indexes):
    """A duplicate row raises, and nothing about the table changes."""
    options = {
        "using": alias,
        "drop_constraints": drop_constraints,
        "drop_indexes": drop_indexes,
    }
    MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING, **options)
    before = schema(alias)

    with pytest.raises(IntegrityError):
        MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING, **options)

    assert schema(alias) == before
    assert MockObject.objects.using(alias).count() == 1


@pytest.mark.parametrize("alias", ["default", "other"])
def test_good_load_keeps_schema(alias):
    """A load that works puts every rule and index back."""
    before = schema(alias)
    MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING, using=alias)
    assert schema(alias) == before
    assert MockObject.objects.using(alias).count() == 1
