"""Text from files and callers must never run as SQL."""

import contextlib
import functools
import io

import pytest
from django.db import connection, transaction
from django.db.models import F

from postgres_copy.quoting import column_list

from .models import MockObject

pytestmark = pytest.mark.django_db(transaction=True)

MAPPING = {"name": "NAME", "number": "NUMBER"}
ROWS = "NAME,NUMBER\nben,1\n"
NO_DROPS = {"drop_constraints": False, "drop_indexes": False}
ATTACKS = [
    "x'; SELECT nextval($$victim$$); --",
    'x" text); SELECT nextval($$victim$$); --',
    "x'); SELECT nextval($$victim$$); --",
    'x"); SELECT nextval($$victim$$); --',
    "x\\'; SELECT nextval($$victim$$); --",
    "NAME; SELECT nextval($$victim$$); --",
    'NAME" FROM STDIN; SELECT nextval($$victim$$); --',
]
IMPORT_OPTIONS = [
    "delimiter",
    "quote_character",
    "null",
    "encoding",
    "force_not_null",
    "force_null",
    "temp_table_name",
]
EXPORT_OPTIONS = ["delimiter", "null", "quote", "escape", "encoding", "force_quote"]


@pytest.fixture(autouse=True)
def victim():
    """A sequence an attacker would try to advance.

    A sequence keeps its new value even when the transaction rolls back, so a
    later failure cannot hide that injected SQL ran.
    """
    with connection.cursor() as cursor:
        cursor.execute("CREATE SEQUENCE victim")
    yield
    with connection.cursor() as cursor:
        cursor.execute("DROP SEQUENCE IF EXISTS victim")


def survived() -> bool:
    """Check nothing advanced the sequence, on a fresh connection.

    Returns:
        True if nothing did.
    """
    connection.close()
    with connection.cursor() as cursor:
        cursor.execute("SELECT is_called FROM victim")
        return not cursor.fetchone()[0]


def attempt(action) -> None:
    """Run an action that may fail, as long as it fails safely.

    Args:
        action: The call to make.
    """
    # Rejecting the input is fine, whatever the error. survived() is the test.
    with contextlib.suppress(Exception):
        action()


@pytest.mark.parametrize("attack", ATTACKS)
@pytest.mark.parametrize("mapped", [True, False])
def test_header_cannot_run_sql(attack, mapped):
    header = attack.replace('"', '""')
    body = f'NAME,NUMBER,"{header}"\nben,1,x\n'
    mapping = MAPPING if mapped else None
    attempt(lambda: MockObject.objects.from_csv(io.StringIO(body), mapping))
    assert survived()


@pytest.mark.parametrize("attack", ATTACKS)
@pytest.mark.parametrize("option", IMPORT_OPTIONS)
def test_import_option_cannot_run_sql(attack, option):
    value = [attack] if option.startswith("force_") else attack
    attempt(
        lambda: MockObject.objects.from_csv(
            io.StringIO(ROWS), MAPPING, **{option: value}, **NO_DROPS
        )
    )
    assert survived()


@pytest.mark.parametrize("attack", ATTACKS)
@pytest.mark.parametrize("option", EXPORT_OPTIONS)
def test_export_option_cannot_run_sql(attack, option):
    MockObject.objects.create(name="ben", number=1)
    values = [attack, [attack]] if option == "force_quote" else [attack]
    for value in values:
        attempt(functools.partial(MockObject.objects.to_csv, **{option: value}))
        assert survived()


@pytest.mark.parametrize("header", ['na"me', "na'me", "na%me", "na me", "a\\b"])
def test_unusual_headers_load(header):
    body = '"{}",NUMBER\nben,1\n'.format(header.replace('"', '""'))
    mapping = {"name": header, "number": "NUMBER"}
    assert MockObject.objects.from_csv(io.StringIO(body), mapping) == 1
    assert MockObject.objects.get().name == "BEN"


@pytest.mark.parametrize("null", ["N'A", "%", "\\N"])
def test_unusual_null_strings_round_trip(null):
    body = io.StringIO(f"NAME,NUMBER\nben,{null}\n")
    MockObject.objects.from_csv(body, MAPPING, null=null)
    assert MockObject.objects.get().number is None
    assert null.encode() in MockObject.objects.to_csv(null=null)


@pytest.mark.parametrize("character", ["'", "%", "\t", "|"])
def test_unusual_delimiters_round_trip(character):
    body = io.StringIO(f"NAME{character}NUMBER\nben{character}1\n")
    MockObject.objects.from_csv(body, MAPPING, delimiter=character)
    out = MockObject.objects.to_csv(None, "name", "number", delimiter=character)
    assert f"BEN{character}1".encode() in out.replace(b'"', b"")


@pytest.mark.parametrize("character", ["'", "%", "|"])
def test_unusual_quote_and_escape_characters_export(character):
    MockObject.objects.create(name="ben", number=1)
    out = MockObject.objects.to_csv(
        None, "name", quote=character, escape=character, force_quote=True
    )
    assert f"{character}ben{character}".encode() in out


def test_force_quote_accepts_other_names():
    assert column_list(1) == '"1"'
    assert column_list(["a b", '"C"', "d"]) == '"a b", "C", d'


def test_export_with_a_filter_and_a_percent_option():
    MockObject.objects.create(name="ben", number=1)
    query = MockObject.objects.filter(name__contains="e")
    assert b"ben%1" in query.to_csv(None, "name", "number", delimiter="%")


def test_rollback_cannot_hide_a_run():
    with contextlib.suppress(ZeroDivisionError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT nextval($$victim$$)")
        raise ZeroDivisionError
    assert not survived()


def test_percent_in_the_query_and_in_an_option():
    """A `%` in a column alias is left alone when there are no parameters."""
    psycopg_compat = pytest.importorskip("psycopg")
    assert psycopg_compat
    MockObject.objects.create(name="ben", number=1)
    query = MockObject.objects.annotate(**{"rate%s": F("number")})
    out = query.to_csv(None, "name", "rate%s", delimiter="%")
    assert out.splitlines()[0] == b'name%"rate%s"'


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ('"last,name"', '"last,name"'),
        ('name, "a,b",c', 'name, "a,b", c'),
        ('"a""b,c"', '"a""b,c"'),
        ('"open,name', '"""open", name'),
    ],
)
def test_force_quote_keeps_commas_inside_quotes(given, expected):
    assert column_list(given) == expected


def test_force_quote_leaves_dollar_names_bare():
    assert column_list("RATE$USD") == "RATE$USD"
    assert column_list("$$x") == '"$$x"'
