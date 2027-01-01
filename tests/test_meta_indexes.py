"""Indexes declared in `Meta.indexes` are dropped and rebuilt when asked."""

import io

import pytest
from django.db import IntegrityError, connections

from .models import Indexed

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "other"])

DECLARED = {index.name for index in Indexed._meta.indexes}
ROWS = "name,code,number\nben,a,1\njoe,b,9\n"


def definitions(alias: str = "default") -> dict[str, str]:
    """Read how every index on the table is defined.

    Args:
        alias: The database.

    Returns:
        Definitions keyed by index name.
    """
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = %s",
            [Indexed._meta.db_table],
        )
        return dict(cursor.fetchall())


def dropped_by(action, alias: str = "default") -> set[str]:
    """Run something and note which declared indexes it drops.

    Args:
        action: The call to make.
        alias: The database.

    Returns:
        The names.
    """
    statements = []

    def record(execute, sql, params, many, context):
        statements.append(str(sql))
        return execute(sql, params, many, context)

    with connections[alias].execute_wrapper(record):
        action()
    return {
        name
        for name in DECLARED
        for sql in statements
        if sql.startswith("DROP INDEX") and f'"{name}"' in sql
    }


def load(text: str = ROWS, **options: object) -> int:
    """Load rows.

    Args:
        text: The CSV.
        **options: Options for `from_csv`.

    Returns:
        The number of rows.
    """
    return Indexed.objects.from_csv(io.StringIO(text), **options)


@pytest.mark.parametrize("alias", ["default", "other"])
def test_dropped_and_rebuilt_exactly(alias):
    before = definitions(alias)
    assert set(before) >= DECLARED
    assert dropped_by(lambda: load(drop_indexes=True, using=alias), alias) == DECLARED
    assert definitions(alias) == before


@pytest.mark.parametrize("options", [{}, {"drop_constraints": True}])
def test_left_alone_unless_indexes_are_dropped(options):
    assert dropped_by(lambda: load(**options)) == set()


def test_failed_load_keeps_them():
    before = definitions()
    load()
    first = Indexed.objects.first().pk
    with pytest.raises(IntegrityError):
        load(f"id,name,code,number\n{first},x,y,1\n", drop_indexes=True)
    assert definitions() == before


def test_an_index_that_was_not_there_is_not_created():
    index = Indexed._meta.indexes[0]
    with connections["default"].schema_editor() as editor:
        editor.remove_index(Indexed, index)
    try:
        before = definitions()
        load(drop_indexes=True)
        assert definitions() == before
    finally:
        with connections["default"].schema_editor() as editor:
            editor.add_index(Indexed, index)


def test_dropping_and_restoring_by_hand():
    before = definitions()
    queryset = Indexed.objects.all()
    queryset.drop_indexes()
    assert not DECLARED & set(definitions())
    queryset.restore_indexes()
    assert definitions() == before


def test_restoring_on_its_own_adds_what_is_missing():
    before = definitions()
    Indexed.objects.all().drop_indexes()
    Indexed.objects.all().restore_indexes()
    assert definitions() == before


def test_dropping_twice_still_restores_everything():
    before = definitions()
    queryset = Indexed.objects.all()
    queryset.drop_indexes()
    queryset.drop_indexes()
    queryset.restore_indexes()
    assert definitions() == before
