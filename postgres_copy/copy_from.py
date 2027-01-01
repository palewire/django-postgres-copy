"""Handlers for working with PostgreSQL's COPY command."""

import contextlib
import csv
import logging
import pathlib
import sys
import tempfile
import typing
from collections import OrderedDict
from io import TextIOWrapper

from django.contrib.humanize.templatetags.humanize import intcomma
from django.core.exceptions import FieldDoesNotExist
from django.db import NotSupportedError, ProgrammingError, connections, router
from django.db.backends.utils import CursorWrapper
from django.db.models import Field, Model

from .psycopg_compat import CursorProtocol, copy_from
from .quoting import escape_name, quote_literal, quote_name
from .upsert import TARGET, ConflictOptions, Upsert

logger = logging.getLogger(__name__)

# The first PostgreSQL release with ON CONFLICT.
ON_CONFLICT_VERSION = 90500

# How much of a stream to copy to disk at a time.
CHUNK_SIZE = 1024 * 1024
BYTE_ORDER_MARK = "\ufeff"


def _without_byte_order_mark(lines: typing.Iterable[str]) -> typing.Iterator[str]:
    r"""Drop the invisible mark some programs, such as Excel, put first.

    Args:
        lines: The lines of a text file.

    Yields:
        The same lines, with the mark removed from the first.

    Examples:
        >>> list(_without_byte_order_mark(["\ufeffname", "ben"]))
        ['name', 'ben']
    """
    for number, line in enumerate(lines):
        yield line if number else line.removeprefix(BYTE_ORDER_MARK)


class TemplatedField(typing.Protocol):
    """A model field that carries a `copy_template` string."""

    copy_template: str


class CopyMapping:
    """Maps comma-delimited file to Django model and loads it into PostgreSQL database using COPY command."""

    def __init__(
        self,
        model: type[Model],
        csv_path_or_obj: str | typing.BinaryIO | typing.TextIO,
        mapping: dict[str, str],
        using: str | None = None,
        delimiter: str = ",",
        quote_character: str | None = None,
        null: str | None = None,
        force_not_null: list[str] | None = None,
        force_null: list[str] | None = None,
        encoding: str | None = None,
        ignore_conflicts: bool = False,
        static_mapping: typing.Mapping[str, str | None] | None = None,
        temp_table_name: str | None = None,
        **conflict_options: typing.Unpack[ConflictOptions],
    ) -> None:
        """Set up the mapping, open the CSV and validate everything.

        Args:
            model: The Django model to load the data into.
            csv_path_or_obj: A path to a CSV file or an open file object.
            mapping: A dictionary of model field names to CSV header names.
            using: The name of the database to load into. Defaults to the
                router's choice for writes.
            delimiter: The character separating the CSV fields.
            quote_character: The character used to quote CSV fields.
            null: The string that represents null in the CSV.
            force_not_null: Columns where empty values are not treated as null.
            force_null: Columns where quoted empty values are treated as null.
            encoding: The encoding of the CSV file.
            ignore_conflicts: Whether to skip rows that conflict on insert.
            static_mapping: A dictionary of model field names to fixed values.
            temp_table_name: The name of the temporary table to COPY into.
            **conflict_options: `update_conflicts`, `unique_fields`,
                `update_fields` and `ignore_unchanged`, to update rows that
                already exist.

        Raises:
            ValueError: If the CSV path does not exist or the mapping is invalid.
            TypeError: If the database is not PostgreSQL.
            NotSupportedError: If ignore_conflicts is not supported by the database.
        """
        # Set the required arguments
        self.model = model
        self.csv_path_or_obj = csv_path_or_obj

        # If the CSV is not a file object already ...
        self.csv_file: typing.TextIO | typing.BinaryIO
        if hasattr(csv_path_or_obj, "read"):
            source = typing.cast("typing.TextIO | typing.BinaryIO", csv_path_or_obj)
            self.csv_file = self._rewindable(source)
            # A copy made here is ours to close. A caller's own file is not.
            self._owns_file = self.csv_file is not source
        else:
            # We know it's a string path at this point
            csv_path = typing.cast("str", csv_path_or_obj)
            # ... verify the path exists ...
            if not pathlib.Path(csv_path).exists():
                raise ValueError("CSV path does not exist")
            # ... then open it up.
            # The file stays open until copy() closes it.
            self.csv_file = self._open_csv(csv_path)
            self._owns_file = True

        with self._closing_on_error():
            # Hook in the other optional settings
            self.quote_character = quote_character
            self.delimiter = delimiter
            self.null = null
            self.force_not_null = force_not_null
            self.force_null = force_null
            self.encoding = encoding
            self.supports_ignore_conflicts = True
            self.ignore_conflicts = ignore_conflicts
            if static_mapping is not None:
                self.static_mapping = OrderedDict(static_mapping)
            else:
                self.static_mapping = OrderedDict()

            # Line up the database connection
            if using is not None:
                self.using = using
            else:
                self.using = router.db_for_write(model)
            self.conn = connections[self.using]
            self.backend = self.conn.ops

            # Verify it is PostgreSQL
            if self.conn.vendor != "postgresql":
                raise TypeError("Only PostgreSQL backends supported")

            # Check if it is PSQL 9.5 or greater, which determines if ignore_conflicts is supported
            self.supports_ignore_conflicts = self.is_postgresql_9_5()
            if self.ignore_conflicts and not self.supports_ignore_conflicts:
                raise NotSupportedError(
                    "This database backend does not support ignoring conflicts."
                )

            # Pull the CSV headers
            self.headers = self.get_headers()

            # Map them to the model
            self.mapping = self.get_mapping(mapping)

            # Make sure the everything is legit
            self.validate_mapping()

            self.upsert = Upsert.from_options(
                model,
                conflict_options,
                [*self.mapping, *self.static_mapping],
                self.ignore_conflicts,
            )

            # Configure the name of our temporary table to COPY into
            self.temp_table_name = (
                temp_table_name or f"temp_{self.model._meta.db_table}"
            )

    @staticmethod
    def _open_csv(csv_path: str) -> typing.TextIO:
        """Open a CSV file and hand it back without closing it.

        The caller owns the file. `copy()` closes it once the data is loaded.

        Args:
            csv_path: The path to the CSV file.

        Returns:
            The open text file.
        """
        return pathlib.Path(csv_path).open()

    @contextlib.contextmanager
    def _closing_on_error(self) -> typing.Generator[None, None, None]:
        """Close a file this object opened if something goes wrong.

        Yields:
            Nothing.

        Examples:
            >>> with mapping._closing_on_error():  # doctest: +SKIP
            ...     mapping.save()
        """
        try:
            yield
        except BaseException:
            if self._owns_file:
                self.csv_file.close()
            raise

    @staticmethod
    def _rewindable(
        source: typing.TextIO | typing.BinaryIO,
    ) -> typing.TextIO | typing.BinaryIO:
        """Make sure the file can be read twice: for its headers, then its rows.

        Args:
            source: An open file or stream.

        Returns:
            The source if it can rewind. Otherwise a temporary copy of it.

        Examples:
            >>> CopyMapping._rewindable(io.StringIO("a")).read()  # doctest: +SKIP
            'a'
        """
        seekable = getattr(source, "seekable", None)
        if seekable() if callable(seekable) else hasattr(source, "seek"):
            return source

        chunk = source.read(CHUNK_SIZE)
        if isinstance(chunk, bytes):
            binary = CopyMapping._temporary_binary_file()
            try:
                while isinstance(chunk, bytes) and chunk:
                    binary.write(chunk)
                    chunk = source.read(CHUNK_SIZE)
            except BaseException:
                binary.close()
                raise
            copy: typing.TextIO | typing.BinaryIO = binary
        else:
            text = CopyMapping._temporary_text_file()
            try:
                while isinstance(chunk, str) and chunk:
                    text.write(chunk)
                    chunk = source.read(CHUNK_SIZE)
            except BaseException:
                text.close()
                raise
            copy = text
        copy.seek(0)
        # copy() closes what it loads, so close the original here.
        if hasattr(source, "close"):
            source.close()
        return copy

    @staticmethod
    def _temporary_binary_file() -> typing.BinaryIO:
        """Open a temporary file for bytes. It is deleted when closed.

        Returns:
            The open file.

        Examples:
            >>> CopyMapping._temporary_binary_file().close()
        """
        return tempfile.TemporaryFile("w+b")

    @staticmethod
    def _temporary_text_file() -> typing.TextIO:
        """Open a temporary file for text. It is deleted when closed.

        Returns:
            The open file.

        Examples:
            >>> CopyMapping._temporary_text_file().close()
        """
        return tempfile.TemporaryFile("w+", encoding="utf-8", newline="")

    def save(self, silent: bool = False, stream: typing.TextIO = sys.stdout) -> int:
        """Save the contents of the CSV file to the database.

        Override this method and use `self.create(cursor)`,
        `self.copy(cursor)`, `self.insert(cursor)`, and `self.drop(cursor)`
        if you need functionality other than the default create/copy/insert/drop
        workflow.

        Args:
            silent: By default, non-fatal error notifications are printed to
                stdout, but this may be set to disable these notifications.
            stream: Status information will be written to this file handle.
                Defaults to `sys.stdout`, but any object with a `write` method
                is supported.

        Returns:
            The number of rows inserted.
        """
        with self._closing_on_error():
            logger.debug("Loading CSV to %s", self.model.__name__)
            if not silent:
                stream.write(f"Loading CSV to {self.model.__name__}\n")

            # Connect to the database
            with self.conn.cursor() as c:
                self.create(c)
                self.copy(c)
                insert_count = self.insert(c)
                self.drop(c)

            if not silent:
                stream.write(f"{intcomma(insert_count)} records loaded\n")

            return insert_count

    def is_postgresql_9_5(self) -> bool:
        """Check whether the database is PostgreSQL 9.5 or newer.

        Returns:
            True if the server version supports ON CONFLICT.
        """
        pg_version = getattr(self.conn, "pg_version", 0)
        return bool(pg_version >= ON_CONFLICT_VERSION)

    def get_field(self, name: str) -> Field | None:
        """Return the field on the database model matching the provided name.

        Args:
            name: The name of the model field.

        Returns:
            The matching field, or None if there is no such field.
        """
        try:
            field = self.model._meta.get_field(name)
        except FieldDoesNotExist:
            return None
        return field if isinstance(field, Field) else None

    def get_mapping(self, mapping: dict[str, str]) -> dict[str, str]:
        """Return a generated mapping based on the CSV header.

        Args:
            mapping: The user-provided mapping. If empty, the CSV headers are
                mapped to fields of the same name.

        Returns:
            A dictionary of model field names to CSV header names.
        """
        if mapping:
            return OrderedDict(mapping)
        return {name: name for name in self.headers}

    def get_headers(self) -> list[str]:
        """Return the column headers from the csv as a list.

        Returns:
            The header names.

        Raises:
            ValueError: If the file is empty.
        """
        logger.debug("Retrieving headers from %s", self.csv_file)

        # Check if it's a text or binary file
        is_binary = hasattr(self.csv_file, "mode") and "b" in getattr(
            self.csv_file, "mode", ""
        )

        if is_binary:
            # For binary files, we need to wrap it in a TextIOWrapper
            encoding = self.encoding or "utf-8"
            text_file = TextIOWrapper(
                typing.cast("typing.BinaryIO", self.csv_file), encoding=encoding
            )
            csv_reader = csv.reader(
                _without_byte_order_mark(text_file), delimiter=self.delimiter
            )
            headers = next(csv_reader, None)
            # Detach the wrapper so the file stays open
            text_file.detach()
        else:
            # For text files or file-like objects without a mode attribute
            try:
                # Try to read directly
                csv_reader = csv.reader(
                    _without_byte_order_mark(
                        typing.cast("typing.Iterable[str]", self.csv_file)
                    ),
                    delimiter=self.delimiter,
                )
                headers = next(csv_reader, None)
            except (csv.Error, TypeError, AttributeError):
                # If that fails, try the binary approach as a fallback
                self.csv_file.seek(0)
                encoding = self.encoding or "utf-8"
                text_file = TextIOWrapper(
                    typing.cast("typing.BinaryIO", self.csv_file), encoding=encoding
                )
                csv_reader = csv.reader(
                    _without_byte_order_mark(text_file), delimiter=self.delimiter
                )
                headers = next(csv_reader, None)
                text_file.detach()

        # Move back to the top of the file
        self.csv_file.seek(0)

        if headers is None:
            raise ValueError("The CSV file is empty")
        return headers

    def validate_mapping(self) -> None:
        """Verify that the mapping provided by the user is acceptable.

        Raises:
            ValueError: If a header or static field is missing.
            FieldDoesNotExist: If a mapped model field is missing.
        """
        # Make sure all of the CSV headers in the mapping actually exist
        for map_header in self.mapping.values():
            if map_header not in self.headers:
                raise ValueError(f"Header '{map_header}' not found in CSV file")

        # Make sure all the model fields in the mapping actually exist
        for map_field in self.mapping:
            if not self.get_field(map_field):
                raise FieldDoesNotExist(f"Model does not include {map_field} field")

        # Make sure any static mapping columns exist
        for static_field in self.static_mapping:
            if not self.get_field(static_field):
                raise ValueError(f"Model does not include {static_field} field")

    #
    # CREATE commands
    #

    def prep_create(self) -> str:
        """Create a CREATE statement that makes a new temporary table.

        Returns:
            SQL that can be run.
        """
        sql = """CREATE TEMPORARY TABLE %(table_name)s (%(field_list)s);"""
        options = {"table_name": quote_name(self.temp_table_name)}
        field_list = []

        # Loop through all the fields and CSV headers together
        for header in self.headers:
            # Format the SQL create statement
            string = f"{quote_name(header)} text"

            # Add the string to the list
            field_list.append(string)

        # Join all the field strings together
        options["field_list"] = ", ".join(field_list)

        # Mash together the SQL and pass it out
        return sql % options

    def create(self, cursor: CursorWrapper) -> None:
        """Generate and run create sql for the temp table.

        Runs a DROP on same prior to CREATE to avoid collisions.

        Args:
            cursor: A cursor object on the db.
        """
        logger.debug("Running CREATE command")
        self.drop(cursor)
        create_sql = self.prep_create()
        logger.debug(create_sql)
        cursor.execute(create_sql)

    #
    # COPY commands
    #

    def prep_copy(self) -> str:
        """Create a COPY statement that loads the CSV into a temporary table.

        Returns:
            SQL that can be run.
        """
        sql = """
            COPY %(db_table)s (%(header_list)s)
            FROM STDIN
            WITH CSV HEADER %(extra_options)s;
        """
        options = {
            "db_table": quote_name(self.temp_table_name),
            "extra_options": "",
            "header_list": ", ".join([quote_name(h) for h in self.headers]),
        }
        # Every value is quoted by the driver and every name is escaped.
        if bool(self.quote_character):
            quote = quote_literal(self.conn, self.quote_character)
            options["extra_options"] += f" QUOTE {quote}"
        if self.delimiter:
            delimiter = quote_literal(self.conn, self.delimiter)
            options["extra_options"] += f" DELIMITER {delimiter}"
        if self.null is not None:
            null = quote_literal(self.conn, self.null)
            options["extra_options"] += f" NULL {null}"
        if self.force_not_null is not None:
            force_not_null = ",".join(quote_name(s) for s in self.force_not_null)
            options["extra_options"] += f" FORCE NOT NULL {force_not_null}"
        if self.force_null is not None:
            force_null = ",".join(quote_name(s) for s in self.force_null)
            options["extra_options"] += f" FORCE NULL {force_null}"
        if bool(self.encoding):
            encoding = quote_literal(self.conn, self.encoding)
            options["extra_options"] += f" ENCODING {encoding}"
        return sql % options

    def pre_copy(self, cursor: CursorWrapper) -> None:
        """Run before the COPY. An empty hook that subclasses may override.

        Args:
            cursor: A cursor object on the db.
        """

    def copy(self, cursor: CursorWrapper) -> None:
        """Generate and run the COPY command to copy data from csv to temp table.

        Calls `self.pre_copy(cursor)` and `self.post_copy(cursor)` respectively
        before and after running copy.

        Args:
            cursor: A cursor object on the db.
        """
        # Run pre-copy hook
        self.pre_copy(cursor)

        logger.debug("Running COPY command")
        copy_sql = self.prep_copy()
        logger.debug(copy_sql)
        copy_from(
            typing.cast("CursorProtocol", cursor),
            copy_sql,
            self.csv_file,
        )

        # At this point all data has been loaded to the temp table
        if hasattr(self.csv_file, "close"):
            self.csv_file.close()

        # Run post-copy hook
        self.post_copy(cursor)

    def post_copy(self, cursor: CursorWrapper) -> None:
        """Run after the COPY. An empty hook that subclasses may override.

        Args:
            cursor: A cursor object on the db.
        """

    #
    # INSERT commands
    #

    def insert_suffix(self) -> str:
        """Prepare the suffix to the insert query.

        Returns:
            The SQL suffix.
        """
        if self.upsert is not None:
            return self.upsert.suffix()
        if self.ignore_conflicts:
            return """
                ON CONFLICT DO NOTHING;
            """
        return ";"

    def _order_by(self, quoted_columns: list[str]) -> str:
        """Sort rows for an upsert. Ordinary loads keep the file's order.

        Args:
            quoted_columns: The quoted columns being inserted.

        Returns:
            An ORDER BY clause, or nothing.

        Examples:
            >>> mapping._order_by(['"name"'])  # doctest: +SKIP
        """
        if self.upsert is None:
            return ""
        columns = [name[1:-1] for name in quoted_columns]
        return self.upsert.order_by(columns, columns[: len(self.mapping)])

    def _reject_repeated_keys(self, cursor: CursorWrapper) -> None:
        """Fail if the file repeats a key that `ignore_unchanged` would hide.

        Args:
            cursor: A cursor object on the db.

        Raises:
            ProgrammingError: If a key appears twice.

        Examples:
            >>> mapping._reject_repeated_keys(cursor)  # doctest: +SKIP
        """
        if self.upsert is None or not self.upsert.ignore_unchanged:
            return
        keys = []
        for field_name, header in self.mapping.items():
            field = self.get_field(field_name)
            if field is not None and field.column in self.upsert.unique:
                keys.append(self._insert_expression(field_name, header))
        # A null from `static_mapping` means no row can match another.
        blank = any(
            value is None
            and getattr(self.get_field(name), "column", name) in self.upsert.unique
            for name, value in self.static_mapping.items()
        )
        if blank and not self.upsert.nulls_match:
            return
        cursor.execute(
            self.upsert.repeats_query(quote_name(self.temp_table_name), keys)
        )
        if cursor.fetchone() is not None:
            raise ProgrammingError(
                "ON CONFLICT DO UPDATE command cannot affect row a second time: "
                "the same key appears more than once in the CSV."
            )

    def _select_expression(self, field_name: str, header: str) -> str:
        """Write the SQL that turns a CSV column into a field's value.

        Args:
            field_name: The model field.
            header: The CSV column.

        Returns:
            The SQL expression.

        Examples:
            >>> mapping._select_expression("name", "NAME")  # doctest: +SKIP
        """
        # Pull the field object from the model
        field = self.get_field(field_name)
        string = ""
        if field is not None:
            field_type = field.db_type(self.conn)
            if field_type in ["serial", "bigserial"]:
                field_type = "integer"

            # Format the SQL
            string = f"cast({quote_name(header)} as {field_type})"

            # Apply a datatype template override, if it exists
            if hasattr(field, "copy_template"):
                # Templates put the name between their own double quotes.
                string = typing.cast("TemplatedField", field).copy_template % {
                    "name": escape_name(header)
                }

            # Apply a field specific template override, if it exists
            template_method = f"copy_{field.name}_template"
            if hasattr(self.model, template_method):
                template = getattr(self.model(), template_method)()
                string = template % {"name": escape_name(header)}
        return str(string)

    def _insert_expression(self, field_name: str, header: str) -> str:
        """Write the value to insert, comparing upsert keys as the column does.

        The temporary table holds plain text, so a key needs the column's
        collation to be sorted and matched the way the real table would.

        Args:
            field_name: The model field.
            header: The CSV column.

        Returns:
            The SQL expression.

        Examples:
            >>> mapping._insert_expression("name", "NAME")  # doctest: +SKIP
        """
        expression = self._select_expression(field_name, header)
        field = self.get_field(field_name)
        if self.upsert is None or field is None:
            return expression
        collation = field.db_parameters(self.conn).get("collation")
        if field.column not in self.upsert.unique or collation is None:
            return expression
        return f"({expression}) COLLATE {quote_name(str(collation))}"

    def prep_insert(self) -> str:
        """Create an INSERT statement for the temporary table's data.

        It reorders and cleans up the fields from the temporary table for
        insertion into the Django model.

        Returns:
            SQL that can be run.
        """
        sql = """
            INSERT INTO "%(model_table)s"%(alias)s (%(model_fields)s) (
            SELECT %(temp_fields)s
            FROM %(temp_table)s%(order_by)s)%(insert_suffix)s
        """
        options = {
            "model_table": self.model._meta.db_table,
            "temp_table": quote_name(self.temp_table_name),
            "insert_suffix": self.insert_suffix(),
        }

        #
        # The model fields to be inserted into
        #

        model_fields = []
        for field_name in self.mapping:
            field = self.get_field(field_name)
            if field is not None:
                model_fields.append(f'"{field.get_attname_column()[1]}"')

        for name in self.static_mapping:
            column = getattr(self.get_field(name), "column", name)
            model_fields.append(f'"{column}"')

        options["model_fields"] = ", ".join(model_fields)
        options["order_by"] = self._order_by(model_fields)
        options["alias"] = "" if self.upsert is None else f" AS {TARGET}"

        #
        # The temp fields to SELECT from
        #

        temp_fields = [
            self._insert_expression(field_name, header)
            for field_name, header in self.mapping.items()
        ]

        # Tack on static fields
        for v in self.static_mapping.values():
            # The database driver quotes the value, so it stays plain text.
            temp_fields.append("NULL" if v is None else quote_literal(self.conn, v))

        # Join it all together
        options["temp_fields"] = ", ".join(temp_fields)

        # Pass it out
        return sql % options

    def pre_insert(self, cursor: CursorWrapper) -> None:
        """Run before the INSERT. An empty hook that subclasses may override.

        Args:
            cursor: A cursor object on the db.
        """

    def insert(self, cursor: CursorWrapper) -> int:
        """Generate and run the INSERT command to move data to the concrete table.

        Calls `self.pre_insert(cursor)` and `self.post_insert(cursor)`
        respectively before and after running the insert.

        Args:
            cursor: A cursor object on the db.

        Returns:
            The count of rows inserted.
        """
        # Pre-insert hook
        self.pre_insert(cursor)

        self._reject_repeated_keys(cursor)

        logger.debug("Running INSERT command")
        insert_sql = self.prep_insert()
        logger.debug(insert_sql)
        cursor.execute(insert_sql)
        insert_count = cursor.rowcount
        logger.debug("%s rows inserted", insert_count)

        # Post-insert hook
        self.post_insert(cursor)

        # Return the row count
        return insert_count if isinstance(insert_count, int) else 0

    def post_insert(self, cursor: CursorWrapper) -> None:
        """Run after the INSERT. An empty hook that subclasses may override.

        Args:
            cursor: A cursor object on the db.
        """

    #
    # DROP commands
    #

    def prep_drop(self) -> str:
        """Create a DROP statement that gets rid of the temporary table.

        Returns:
            SQL that can be run.
        """
        return f"DROP TABLE IF EXISTS {quote_name(self.temp_table_name)};"

    def drop(self, cursor: CursorWrapper) -> None:
        """Generate and run the DROP command for the temp table.

        Args:
            cursor: A cursor object on the db.
        """
        logger.debug("Running DROP command")
        drop_sql = self.prep_drop()
        logger.debug(drop_sql)
        cursor.execute(drop_sql)
