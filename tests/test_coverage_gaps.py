"""Paths that nothing else exercised, including awkward input."""

import io
from unittest import mock

import pytest
from django.db import NotSupportedError, connections

from postgres_copy import CopyMapping
from postgres_copy.copy_to import CopyToQuery, SQLCopyToCompiler

from .models import MockObject

pytestmark = pytest.mark.django_db(transaction=True)

MAPPING = {"name": "NAME", "number": "NUMBER"}
TWO_ROWS = "NAME,NUMBER\nben,1\njoe,2\n"


class Stream:
    """A readable source with no seek, close or mode, like a network response."""

    def __init__(self, text: str) -> None:
        self._buffer = io.StringIO(text)

    def read(self, size: int = -1) -> str:
        return self._buffer.read(size)

    def readline(self) -> str:
        return self._buffer.readline()

    def __iter__(self):
        return iter(self.readline, "")


class BinaryStream:
    """A binary source that can be read but not rewound or iterated."""

    closed = False

    def __init__(self, data: bytes) -> None:
        self.read = self.read1 = io.BytesIO(data).read

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False

    def flush(self) -> None:
        pass


def test_binary_file_without_a_mode():
    assert MockObject.objects.from_csv(io.BytesIO(TWO_ROWS.encode()), MAPPING) == 2


@pytest.mark.xfail(reason="Reading the header consumes it, so COPY skips a row")
def test_stream_that_cannot_rewind_keeps_every_row():
    assert MockObject.objects.from_csv(Stream(TWO_ROWS), MAPPING) == 2


def test_empty_delimiter_uses_the_default():
    mapping = CopyMapping(MockObject, io.StringIO(TWO_ROWS), MAPPING)
    mapping.delimiter = ""
    assert "DELIMITER" not in mapping.prep_copy()


def test_serial_columns_are_read_as_integers():
    mapping = CopyMapping(
        MockObject, io.StringIO("ID,NAME\n7,ben\n"), {"id": "ID", "name": "NAME"}
    )
    field = MockObject._meta.get_field("id")
    with mock.patch.object(field, "db_type", return_value="bigserial"):
        assert 'cast("ID" as integer)' in mapping.prep_insert()


def test_mapping_to_something_that_is_not_a_column():
    mapping = CopyMapping(MockObject, io.StringIO(TWO_ROWS), MAPPING)
    with mock.patch.object(mapping, "get_field", return_value=None):
        assert "cast(" not in mapping.prep_insert()


def test_ignore_conflicts_needs_a_new_enough_server():
    with (
        mock.patch.object(CopyMapping, "is_postgresql_9_5", return_value=False),
        pytest.raises(NotSupportedError),
    ):
        CopyMapping(MockObject, io.StringIO(TWO_ROWS), MAPPING, ignore_conflicts=True)


def test_compiler_finds_its_own_connection():
    compiler = CopyToQuery(MockObject).get_compiler(using="other")
    assert isinstance(compiler, SQLCopyToCompiler)
    assert compiler.connection.alias == connections["other"].alias


def test_binary_stream_that_cannot_rewind_reads_headers():
    mapping = CopyMapping(MockObject, Stream(TWO_ROWS), MAPPING)
    mapping.csv_file = BinaryStream(TWO_ROWS.encode())
    assert mapping.get_headers() == ["NAME", "NUMBER"]


@pytest.mark.parametrize("target", [io.StringIO, io.BytesIO])
def test_export_accepts_plain_bytes_from_the_driver(target):
    """psycopg 3 usually yields memoryviews, but plain bytes work too."""
    psycopg_compat = pytest.importorskip("postgres_copy.psycopg_compat")
    cursor = mock.MagicMock()
    cursor.copy.return_value.__enter__.return_value.read.side_effect = [b"a,1\n", b""]
    if not hasattr(psycopg_compat, "_psycopg_version"):
        pytest.skip("psycopg 3 only")
    destination = target()
    psycopg_compat.copy_to(cursor, "COPY", [], destination)
    assert destination.getvalue() in ("a,1\n", b"a,1\n")


@pytest.mark.parametrize("option", ["drop_constraints", "drop_indexes"])
def test_restore_skips_what_was_never_dropped(option):
    """A drop that fails leaves the rule in place, so restoring must not add it."""
    queryset = MockObject.objects.all()
    with mock.patch.object(type(queryset), "edit_schema"):
        options = {"drop_constraints": False, "drop_indexes": False, option: True}
        assert (
            MockObject.objects.from_csv(io.StringIO(TWO_ROWS), MAPPING, **options) == 2
        )
