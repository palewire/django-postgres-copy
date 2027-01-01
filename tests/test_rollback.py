"""A failed load must leave the table, its rules and its indexes as they were."""

import io
from unittest import mock

import pytest
from django.db import IntegrityError, connections, models, transaction

from .models import IndexThenKeyMockObject, MockObject, TwoKeysMockObject

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "other"])

MAPPING = {"name": "NAME", "number": "NUMBER"}
DROP = {"drop_constraints": True, "drop_indexes": True}
ONE_ROW = "NAME,NUMBER\nben,1\n"


def schema(alias: str, model: type[models.Model] = MockObject) -> set[str]:
    """List the names of the constraints and indexes on the table.

    Args:
        alias: The database to inspect.
        model: The model whose table to inspect.

    Returns:
        The names.

    Examples:
        >>> schema("default")  # doctest: +SKIP
    """
    connection = connections[alias]
    with connection.cursor() as cursor:
        table = model._meta.db_table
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
    MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING, using=alias, **DROP)
    assert schema(alias) == before
    assert MockObject.objects.using(alias).count() == 1


def test_load_with_constraint_that_cannot_be_dropped():
    """A rule another table depends on stays, and a valid load still works."""
    table = MockObject._meta.db_table
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "CREATE TABLE depends_on_mock (name varchar(500), num integer, "
            f"FOREIGN KEY (name, num) REFERENCES {table} (name, num))"
        )
    try:
        before = schema("default")
        MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING, **DROP)
        assert schema("default") == before
        assert MockObject.objects.count() == 1
    finally:
        with connections["default"].cursor() as cursor:
            cursor.execute("DROP TABLE depends_on_mock")


@pytest.mark.parametrize("alias", ["default", "other"])
def test_deferred_foreign_keys_do_not_block_restoring_indexes(alias):
    """A load with foreign keys works when only indexes are dropped."""
    manager = MockObject.objects.db_manager(alias)
    parent = manager.create(name="parent", number=0)
    before = schema(alias)
    manager.from_csv(
        io.StringIO(f"NAME,NUMBER,PARENT\nben,1,{parent.pk}\n"),
        {**MAPPING, "parent": "PARENT"},
        using=alias,
        drop_constraints=False,
        drop_indexes=True,
    )
    assert schema(alias) == before
    assert manager.count() == 2


@pytest.mark.parametrize("alias", ["default", "other"])
def test_skipped_drop_leaves_the_transaction_usable(alias):
    """A database error while dropping does not spoil the transaction."""

    class Editor:
        connection = connections[alias]

        def run_bad_sql(self):
            with self.connection.cursor() as cursor:
                cursor.execute("SELECT * FROM no_such_table")

    with transaction.atomic(using=alias):
        MockObject.objects.all().edit_schema(Editor(), "run_bad_sql", ())
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT 1")
            assert cursor.fetchone() == (1,)


@pytest.mark.parametrize("alias", ["default", "other"])
@pytest.mark.parametrize("dropped", ["drop_constraints", "drop_indexes"])
@pytest.mark.parametrize(
    ("model", "columns"),
    [
        (TwoKeysMockObject, ("first", "second")),
        (IndexThenKeyMockObject, ("number", "first")),
    ],
)
def test_foreign_keys_with_one_drop_option(alias, dropped, model, columns):
    """Waiting foreign key checks do not stop the table from being restored."""
    key = MockObject.objects.db_manager(alias).create(name="parent", number=0).pk
    options = {"drop_constraints": False, "drop_indexes": False, dropped: True}
    before = schema(alias, model)
    model.objects.from_csv(
        io.StringIO(f"{columns[0]},{columns[1]}\n{key},{key}\n"),
        {name: name for name in columns},
        using=alias,
        **options,
    )
    assert schema(alias, model) == before
    assert model.objects.using(alias).count() == 1


def test_conditional_rule_is_not_mistaken_for_unique_together():
    """A partial unique index on the same columns does not stand in for it."""
    partial = models.UniqueConstraint(
        fields=["name", "number"],
        condition=models.Q(number__gt=100),
        name="partial_name_number",
    )
    with connections["default"].schema_editor() as editor:
        editor.add_constraint(MockObject, partial)
    try:
        with mock.patch.object(MockObject._meta, "constraints", [partial]):
            before = schema("default")
            MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING, **DROP)
            assert schema("default") == before
    finally:
        with connections["default"].schema_editor() as editor:
            editor.remove_constraint(MockObject, partial)


def test_a_load_leaves_the_table_alone_by_default():
    """Nothing is dropped unless asked, so a load works inside a transaction."""
    with (
        mock.patch.object(MockObject.objects._queryset_class, "edit_schema") as edit,
        transaction.atomic(),
    ):
        MockObject.objects.from_csv(io.StringIO(ONE_ROW), MAPPING)
    edit.assert_not_called()
    assert MockObject.objects.count() == 1
