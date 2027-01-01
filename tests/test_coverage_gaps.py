"""Paths that nothing else exercised, including awkward input."""

import io
from unittest import mock

import pytest
from django.db import NotSupportedError, connections
from django.db.models import Subquery

from postgres_copy import CopyMapping
from postgres_copy.copy_from import _without_byte_order_mark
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


def test_binary_file_without_a_mode():
    assert MockObject.objects.from_csv(io.BytesIO(TWO_ROWS.encode()), MAPPING) == 2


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


class Response(io.RawIOBase):
    """Bytes that cannot rewind, though `seek` exists, like an HTTP response."""

    def __init__(self, data: bytes) -> None:
        self._data = io.BytesIO(data)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        return self._data.readinto(buffer)


@pytest.mark.parametrize("size", [4, 10_000])
@pytest.mark.parametrize(
    "source",
    [lambda: Stream(TWO_ROWS), lambda: Response(TWO_ROWS.encode())],
    ids=["text", "bytes"],
)
def test_streams_that_cannot_rewind_keep_every_row(source, size):
    """Streams load completely, however many reads they take."""
    stream = source()
    with mock.patch("postgres_copy.copy_from.CHUNK_SIZE", size):
        MockObject.objects.from_csv(stream, MAPPING)
    assert sorted(MockObject.objects.values_list("name", flat=True)) == ["BEN", "JOE"]


@pytest.mark.parametrize(
    "source",
    [io.StringIO(""), io.BytesIO(b""), Stream("")],
    ids=["text", "bytes", "stream"],
)
def test_empty_file_says_so(source):
    with pytest.raises(ValueError, match="empty"):
        MockObject.objects.from_csv(source, MAPPING)


@pytest.mark.parametrize("header", ["NAME,NUMBER", '"NAME","NUMBER"'])
@pytest.mark.parametrize("kind", ["text", "bytes", "path", "stream"])
def test_byte_order_mark_is_ignored(header, kind, tmp_path):
    text = f"\ufeff{header}\nben,1\n"
    path = tmp_path / "bom.csv"
    path.write_bytes(text.encode())
    source = {
        "text": io.StringIO(text),
        "bytes": io.BytesIO(text.encode()),
        "path": str(path),
        "stream": Stream(text),
    }[kind]
    assert MockObject.objects.from_csv(source, MAPPING) == 1
    assert MockObject.objects.get().name == "BEN"


def test_static_none_is_stored_as_null():
    MockObject.objects.from_csv(
        io.StringIO("NAME\nben\n"), {"name": "NAME"}, static_mapping={"number": None}
    )
    assert MockObject.objects.get().number is None


def test_byte_order_mark_removal_handles_no_lines():
    assert list(_without_byte_order_mark([])) == []
    marked = ["\ufeffname", "\ufeffben"]
    assert list(_without_byte_order_mark(marked)) == ["name", "\ufeffben"]


class Unclosable:
    """A source that rewinds but has no close method."""

    def __init__(self, text: str) -> None:
        buffer = io.StringIO(text)
        self.read, self.readline, self.seek = (
            buffer.read,
            buffer.readline,
            buffer.seek,
        )

    def __iter__(self):
        return iter(self.readline, "")


def test_source_without_close():
    assert MockObject.objects.from_csv(Unclosable(TWO_ROWS), MAPPING) == 2


@pytest.mark.parametrize(
    ("chunk", "factory"),
    [("NAME\n", "_temporary_text_file"), (b"NAME\n", "_temporary_binary_file")],
)
def test_a_stream_that_fails_leaves_no_open_copy(chunk, factory):
    source = mock.Mock(spec=["read", "seekable"])
    source.seekable.return_value = False
    source.read.side_effect = [chunk, ConnectionError("lost")]
    copy = mock.Mock()
    with (
        mock.patch.object(CopyMapping, factory, return_value=copy),
        pytest.raises(ConnectionError),
    ):
        CopyMapping(MockObject, source, {"name": "NAME"})
    copy.close.assert_called_once_with()


@pytest.mark.parametrize("stage", ["validate_mapping", "insert"])
@pytest.mark.parametrize("kind", ["stream", "path", "callers-file"])
def test_failed_load_closes_only_our_files(stage, kind, tmp_path):
    path = tmp_path / "rows.csv"
    path.write_text(TWO_ROWS)
    mine = io.StringIO(TWO_ROWS)
    source = {"stream": Stream(TWO_ROWS), "path": str(path), "callers-file": mine}[kind]
    seen = []

    def fail(mapping, *args):
        seen.append(mapping.csv_file)
        raise RuntimeError(stage)

    with (
        mock.patch.object(CopyMapping, stage, autospec=True, side_effect=fail),
        pytest.raises(RuntimeError),
    ):
        CopyMapping(MockObject, source, MAPPING).save(silent=True)
    if kind == "callers-file":
        assert seen[0] is mine
        # COPY closes a file once it has read it. Earlier failures leave it open.
        assert mine.closed is (stage == "insert")
    else:
        assert seen[0].closed


@pytest.mark.parametrize("fields", [(), ("name",)])
def test_geometry_is_exported_as_the_database_writes_it(fields):
    """GeoDjango asks for raw bytes with psycopg 2, which cannot be loaded back."""
    MockObject.objects.create(name="ben", number=1)
    field = MockObject._meta.get_field("name")

    def as_bytes(compiler, sql, params):
        return f"{sql}::bytea", params

    with (
        mock.patch.object(field, "geom_type", "POINT", create=True),
        mock.patch.object(field, "select_format", as_bytes, create=True),
    ):
        exported = MockObject.objects.to_csv(None, *fields)
    assert b"ben" in exported
    assert b"\\x62656e" not in exported


def test_an_empty_geometry_subquery_exports_as_null():
    MockObject.objects.create(name="ben", number=1)
    field = MockObject._meta.get_field("name")
    with mock.patch.object(field, "geom_type", "POINT", create=True):
        query = MockObject.objects.annotate(
            missing=Subquery(MockObject.objects.none().values("name"))
        )
        lines = query.to_csv().decode().split()
    assert lines[0].endswith(",missing")
    assert lines[1].endswith(",")
