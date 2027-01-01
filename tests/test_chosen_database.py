"""A load goes to the database the caller chose."""

import io

import pytest
from django.utils.connection import ConnectionDoesNotExist

from .models import MockObject

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "other"])

MAPPING = {"name": "NAME", "number": "NUMBER"}
CHOOSERS = {
    "using": lambda: MockObject.objects.using("other"),
    "db_manager": lambda: MockObject.objects.db_manager("other"),
    "filtered": lambda: MockObject.objects.using("other").filter(number=1),
}


def counts() -> tuple[int, int]:
    """Count the rows in each database.

    Returns:
        The counts for the default and the other database.
    """
    return tuple(MockObject.objects.using(a).count() for a in ("default", "other"))


@pytest.mark.parametrize("chooser", CHOOSERS)
@pytest.mark.parametrize("drop", [True, False])
def test_load_goes_to_the_chosen_database(chooser, drop):
    CHOOSERS[chooser]().from_csv(
        io.StringIO("NAME,NUMBER\nben,1\n"),
        MAPPING,
        drop_constraints=drop,
        drop_indexes=drop,
    )
    assert counts() == (0, 1)


def test_using_argument_wins():
    MockObject.objects.using("other").from_csv(
        io.StringIO("NAME,NUMBER\nben,1\n"), MAPPING, using="default"
    )
    assert counts() == (1, 0)


def test_export_comes_from_the_chosen_database():
    MockObject.objects.using("other").create(name="there", number=1)
    assert MockObject.objects.using("other").to_csv(None, "name").split()[1:] == [
        b"there"
    ]


@pytest.mark.parametrize("choose", ["using", "db_manager"])
def test_unknown_database_loads_nothing(choose):
    queryset = getattr(MockObject.objects, choose)("NotExisted")
    with pytest.raises(ConnectionDoesNotExist):
        queryset.from_csv(io.StringIO("NAME,NUMBER\nben,1\n"), MAPPING)
    assert counts() == (0, 0)
