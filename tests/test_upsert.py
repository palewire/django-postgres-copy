"""Loading rows that may already exist."""

import io
from unittest import mock

import pytest
from django.core.exceptions import FieldDoesNotExist
from django.db import Error, connections, models, transaction

from postgres_copy import CopyMapping

from .models import Excluded, Handle, Member, MockObject, NullKey, Pair

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "other"])

MAPPING = {"email": "EMAIL", "name": "NAME", "score": "SCORE"}
UPSERT = {
    "update_conflicts": True,
    "unique_fields": ["email"],
    "update_fields": ["name", "score"],
}


def csv(*rows: str) -> io.StringIO:
    """Write a CSV of members.

    Args:
        *rows: Lines after the header.

    Returns:
        The file.
    """
    return io.StringIO("".join(f"{line}\n" for line in ("EMAIL,NAME,SCORE", *rows)))


def load(*rows: str, **options: object) -> int:
    """Upsert members.

    Args:
        *rows: Lines after the header.
        **options: Extra or replacement options.

    Returns:
        The number of rows written.
    """
    return Member.objects.from_csv(csv(*rows), MAPPING, **{**UPSERT, **options})


def stored(alias: str = "default") -> list[tuple]:
    """Read the members back.

    Args:
        alias: The database.

    Returns:
        Email, name and score, in email order.
    """
    members = Member.objects.using(alias).order_by("email")
    return list(members.values_list("email", "name", "score"))


def versions() -> dict[str, str]:
    """Read each row's version, which changes whenever it is rewritten.

    Returns:
        Versions keyed by email.
    """
    with connections["default"].cursor() as cursor:
        cursor.execute(f"SELECT email, xmin::text FROM {Member._meta.db_table}")
        return dict(cursor.fetchall())


@pytest.mark.parametrize("ignore_unchanged", [False, True])
def test_adds_new_rows_and_updates_old_ones(ignore_unchanged):
    assert load("a,Ann,1", "b,Bob,2") == 2
    before = versions()
    count = load("a,Ann,1", "b,Robert,3", "c,Cy,4", ignore_unchanged=ignore_unchanged)
    assert stored() == [("a", "Ann", 1), ("b", "Robert", 3), ("c", "Cy", 4)]
    assert count == (2 if ignore_unchanged else 3)
    assert (versions()["a"] == before["a"]) is ignore_unchanged


def test_ignore_unchanged_notices_nulls():
    load("a,,1")
    assert load("a,Ann,1", ignore_unchanged=True) == 1
    assert load("a,,1", ignore_unchanged=True) == 1
    assert load("a,,1", ignore_unchanged=True) == 0
    assert stored() == [("a", None, 1)]


def test_only_the_named_fields_change():
    load("a,Ann,1")
    load("a,Zed,9", update_fields=["score"])
    assert stored() == [("a", "Ann", 9)]


def test_static_mapping_can_be_updated():
    load("a,Ann,1")
    Member.objects.from_csv(
        io.StringIO("EMAIL\na\n"),
        {"email": "EMAIL"},
        static_mapping={"name": "O'B"},
        update_conflicts=True,
        unique_fields=["email"],
        update_fields=["name"],
    )
    assert stored() == [("a", "O'B", 1)]


def test_pk_can_identify_rows():
    first = Member.objects.create(email="a", name="Ann")
    Member.objects.from_csv(
        io.StringIO(f"ID,EMAIL,NAME\n{first.pk},a,Zed\n"),
        {"id": "ID", "email": "EMAIL", "name": "NAME"},
        update_conflicts=True,
        unique_fields=["pk"],
        update_fields=["name"],
    )
    assert Member.objects.get().name == "Zed"


def test_composite_primary_key():
    Pair.objects.create(left=1, right=2, label="old")
    Pair.objects.from_csv(
        io.StringIO("left,right,label\n1,2,new\n1,3,other\n"),
        update_conflicts=True,
        unique_fields=["pk"],
        update_fields=["label"],
    )
    rows = Pair.objects.order_by("right").values_list("label", flat=True)
    assert list(rows) == ["new", "other"]


def test_unique_together_and_templates():
    mapping = {"name": "NAME", "number": "NUMBER", "dt": "DATE"}
    options = {
        "update_conflicts": True,
        "unique_fields": ["name", "number"],
        "update_fields": ["dt"],
    }
    for day in ("01", "02"):
        MockObject.objects.from_csv(
            io.StringIO(f"NAME,NUMBER,DATE\nben,1,2027-01-{day}\n"), mapping, **options
        )
    assert MockObject.objects.get().dt.day == 2
    assert MockObject.objects.get().name == "BEN"


def test_rows_are_inserted_in_key_order():
    load("c,C,3", "a,A,1", "b,B,2")
    emails = Member.objects.order_by("id").values_list("email", flat=True)
    assert list(emails) == ["a", "b", "c"]


@pytest.mark.parametrize("ignore_unchanged", [False, True])
def test_same_key_twice_loads_nothing(ignore_unchanged):
    load("a,Ann,1")
    with pytest.raises(Error, match="second time"):
        load("a,X,2", "a,Y,3", ignore_unchanged=ignore_unchanged)
    assert stored() == [("a", "Ann", 1)]


def test_works_inside_a_transaction():
    with transaction.atomic():
        load("a,Ann,1")
    assert stored() == [("a", "Ann", 1)]


@pytest.mark.parametrize("chooser", ["argument", "queryset"])
def test_chosen_database(chooser):
    if chooser == "argument":
        load("a,Ann,1", using="other")
    else:
        Member.objects.using("other").from_csv(csv("a,Ann,1"), MAPPING, **UPSERT)
    assert (stored(), stored("other")) == ([], [("a", "Ann", 1)])


def test_copy_mapping_takes_the_same_options():
    CopyMapping(Member, csv("a,Ann,1"), MAPPING, **UPSERT).save(silent=True)
    CopyMapping(Member, csv("a,Zed,1"), MAPPING, **UPSERT).save(silent=True)
    assert stored() == [("a", "Zed", 1)]


@pytest.mark.parametrize("option", ["drop_constraints", "drop_indexes"])
def test_cannot_drop_while_updating(option):
    with pytest.raises(ValueError, match="cannot be combined"):
        load("a,Ann,1", **{option: True})
    assert stored() == []


@pytest.mark.parametrize(
    ("options", "error", "message"),
    [
        ({"ignore_conflicts": True}, ValueError, "mutually exclusive"),
        ({"update_fields": None}, ValueError, "requires both"),
        ({"unique_fields": []}, ValueError, "requires both"),
        ({"update_conflicts": False}, ValueError, "require update_conflicts"),
        ({"update_fields": "name"}, ValueError, "as a list"),
        ({"update_fields": ["id"]}, ValueError, "primary key"),
        ({"update_fields": ["pk"]}, ValueError, "primary key"),
        ({"update_fields": ["nope"]}, FieldDoesNotExist, "nope"),
        ({"unique_fields": ["pk"]}, ValueError, "CSV or static_mapping"),
        ({"update_feilds": ["name"]}, TypeError, "update_feilds"),
    ],
)
def test_bad_options_load_nothing(options, error, message):
    with pytest.raises(error, match=message):
        load("a,Ann,1", **options)
    assert stored() == []


def test_a_field_the_load_lacks_cannot_be_updated():
    load("a,Ann,1")
    with pytest.raises(ValueError, match="score"):
        Member.objects.from_csv(
            csv("a,Zed,2"), {"email": "EMAIL", "name": "NAME"}, **UPSERT
        )
    assert stored() == [("a", "Ann", 1)]


def test_relations_without_a_column_are_refused():
    with pytest.raises(ValueError, match="not a database column"):
        MockObject.objects.from_csv(
            io.StringIO("name\nben\n"),
            update_conflicts=True,
            unique_fields=["mockobject"],
            update_fields=["name"],
        )


def test_no_unique_rule_on_the_target():
    with pytest.raises(Error, match="no unique or exclusion constraint"):
        load("a,Ann,1", unique_fields=["name"], update_fields=["score"])


def test_ignore_conflicts_works_with_the_default_options():
    mapping = {"name": "NAME", "number": "NUMBER"}
    for _ in range(2):
        MockObject.objects.from_csv(
            io.StringIO("NAME,NUMBER\nben,1\n"), mapping, ignore_conflicts=True
        )
    assert MockObject.objects.count() == 1


@pytest.mark.parametrize("ignore_unchanged", [False, True])
@pytest.mark.parametrize(
    "rows",
    [("a,Ann,1", "a,Ann,1"), ("a,Ann,1", "a,Zed,2"), ("n,New,1", "n,New,1")],
    ids=["unchanged-twice", "unchanged-then-changed", "new-twice"],
)
def test_repeated_keys_are_refused_however_they_compare(rows, ignore_unchanged):
    load("a,Ann,1")
    with pytest.raises(Error, match="second time"):
        load(*rows, ignore_unchanged=ignore_unchanged)
    assert stored() == [("a", "Ann", 1)]


def test_repeats_are_judged_after_templates():
    """`ben` and `BEN` become the same name before they are compared."""
    with pytest.raises(Error, match="second time"):
        MockObject.objects.from_csv(
            io.StringIO("NAME,NUMBER\nben,1\nBEN,1\n"),
            {"name": "NAME", "number": "NUMBER"},
            update_conflicts=True,
            unique_fields=["name", "number"],
            update_fields=["number"],
            ignore_unchanged=True,
        )
    assert MockObject.objects.count() == 0


def test_blank_keys_may_repeat():
    """Nulls do not match each other, so these are two different rows."""
    mapping = {"name": "NAME", "number": "NUMBER"}
    count = MockObject.objects.from_csv(
        io.StringIO("NAME,NUMBER\nben,\nben,\n"),
        mapping,
        update_conflicts=True,
        unique_fields=["name", "number"],
        update_fields=["number"],
        ignore_unchanged=True,
    )
    assert count == 2


def test_blank_keys_may_not_repeat_when_the_rule_treats_them_as_equal():
    with pytest.raises(Error, match="second time"):
        NullKey.objects.from_csv(
            io.StringIO("code,name\n,a\n,a\n"),
            update_conflicts=True,
            unique_fields=["code"],
            update_fields=["name"],
            ignore_unchanged=True,
        )
    assert NullKey.objects.count() == 0


@pytest.mark.parametrize("ignore_unchanged", [False, True])
@pytest.mark.parametrize(
    ("columns", "static"),
    [
        ("right,label\n2,new\n", {"left": "1"}),
        ("label\nnew\n", {"left": "1", "right": "2"}),
    ],
    ids=["one-static-key", "all-static-keys"],
)
def test_number_keys_from_static_mapping(columns, static, ignore_unchanged):
    Pair.objects.create(left=1, right=2, label="old")
    Pair.objects.from_csv(
        io.StringIO(columns),
        static_mapping=static,
        update_conflicts=True,
        unique_fields=["pk"],
        update_fields=["label"],
        ignore_unchanged=ignore_unchanged,
    )
    assert list(Pair.objects.values_list("label", flat=True)) == ["new"]


def test_repeated_static_keys_are_refused():
    with pytest.raises(Error, match="second time"):
        Pair.objects.from_csv(
            io.StringIO("label\nx\nx\n"),
            static_mapping={"left": "1", "right": "2"},
            update_conflicts=True,
            unique_fields=["pk"],
            update_fields=["label"],
            ignore_unchanged=True,
        )
    assert Pair.objects.count() == 0


def test_blank_static_key_never_repeats():
    count = MockObject.objects.from_csv(
        io.StringIO("NAME\nben\nben\n"),
        {"name": "NAME"},
        static_mapping={"number": None},
        update_conflicts=True,
        unique_fields=["name", "number"],
        update_fields=["name"],
        ignore_unchanged=True,
    )
    assert count == 2


@pytest.mark.parametrize("ignore_unchanged", [False, True])
def test_table_named_excluded(ignore_unchanged):
    Excluded.objects.create(email="a", name="old")
    Excluded.objects.from_csv(
        io.StringIO("email,name\na,new\n"),
        update_conflicts=True,
        unique_fields=["email"],
        update_fields=["name"],
        ignore_unchanged=ignore_unchanged,
    )
    assert Excluded.objects.get().name == "new"


@pytest.fixture
def case_blind_login():
    """Make the login column ignore case, as `db_collation` would."""
    table = Handle._meta.db_table
    field = Handle._meta.get_field("login")
    alter = f"ALTER TABLE {table} ALTER COLUMN login TYPE varchar(100) COLLATE "
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "CREATE COLLATION case_blind (provider = icu, "
            "locale = 'und-u-ks-level2', deterministic = false)"
        )
    try:
        with connections["default"].cursor() as cursor:
            cursor.execute(alter + "case_blind")
        with mock.patch.object(field, "db_collation", "case_blind"):
            yield
    finally:
        with connections["default"].cursor() as cursor:
            cursor.execute(alter + '"default"')
            cursor.execute("DROP COLLATION case_blind")


@pytest.mark.parametrize("ignore_unchanged", [False, True])
def test_repeats_follow_the_columns_collation(case_blind_login, ignore_unchanged):
    Handle.objects.create(login="a", name="Ann")
    with pytest.raises(Error, match="second time"):
        Handle.objects.from_csv(
            io.StringIO("login,name\na,Ann\nA,Ann\n"),
            update_conflicts=True,
            unique_fields=["login"],
            update_fields=["name"],
            ignore_unchanged=ignore_unchanged,
        )
    assert list(Handle.objects.values_list("login", "name")) == [("a", "Ann")]


def test_an_unrelated_rule_does_not_make_blank_keys_equal():
    unrelated = models.UniqueConstraint(
        fields=["number"], name="unrelated", nulls_distinct=False
    )
    with mock.patch.object(MockObject._meta, "constraints", [unrelated]):
        count = MockObject.objects.from_csv(
            io.StringIO("NAME,NUMBER\nben,\nben,\n"),
            {"name": "NAME", "number": "NUMBER"},
            update_conflicts=True,
            unique_fields=["name", "number"],
            update_fields=["number"],
            ignore_unchanged=True,
        )
    assert count == 2


def test_rows_are_sorted_by_the_columns_collation():
    """ "C" puts capitals first, unlike the database's default."""
    field = Handle._meta.get_field("login")
    with mock.patch.object(field, "db_collation", "C"):
        Handle.objects.from_csv(
            io.StringIO("login,name\na,x\nB,y\n"),
            update_conflicts=True,
            unique_fields=["login"],
            update_fields=["name"],
        )
    assert list(Handle.objects.order_by("id").values_list("login", flat=True)) == [
        "B",
        "a",
    ]
