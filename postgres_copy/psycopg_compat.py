"""Compatibility layer between psycopg2 and psycopg3 (psycopg) for COPY operations.

This module provides a unified interface for PostgreSQL COPY operations that works with
both psycopg2 and psycopg3 database drivers. It automatically detects which driver is
available and provides appropriate implementations of copy_to and copy_from functions.

The main differences between psycopg2 and psycopg3 COPY operations:
1. psycopg2 uses copy_expert method which takes an SQL string with parameters already inlined
2. psycopg3 uses a copy method that returns a context manager and accepts parameters separately
3. psycopg3 handles encoding differently, requiring explicit decoding for text destinations

This module abstracts away these differences, allowing code to work with either driver
without modification.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    import contextlib


# Define a protocol for cursor objects that have the methods we need
class CursorProtocol(typing.Protocol):
    """Protocol for database cursor objects."""

    # The connection the cursor belongs to. psycopg2 reads its encoding.
    connection: object

    def copy_expert(self, sql: str, file: typing.TextIO | typing.BinaryIO) -> None:
        """Run a COPY statement with psycopg2."""
        ...

    def copy(
        self, sql: str, params: typing.Sequence[object] | None = None
    ) -> contextlib.AbstractContextManager[typing.Any]:
        """Run a COPY statement with psycopg3."""
        ...


# Define a protocol for file-like objects
class FilelikeProtocol(typing.Protocol):
    """Protocol for file-like objects."""

    def read(self, size: int = -1) -> str | bytes:
        """Read up to size characters or bytes."""
        ...

    def write(self, data: str | bytes) -> int:
        """Write characters or bytes."""
        ...


try:
    # Try to import psycopg (version 3)
    from io import TextIOBase

    import psycopg

    # Just detect the presence of psycopg(3)
    _psycopg_version = psycopg.__name__

    # Buffer size for reading data in chunks
    BUFFER_SIZE = 128 * 1024

    # Type alias for text or binary file-like objects
    FileObj = typing.TextIO | typing.BinaryIO

    def copy_to(
        cursor: CursorProtocol,
        sql: str,
        params: typing.Sequence[object],
        destination: FileObj,
    ) -> None:
        """Copy data from the database to a file-like object using psycopg3.

        Args:
            cursor: A psycopg3 cursor object
            sql: SQL query string with placeholders
            params: Parameters for the SQL query
            destination: A file-like object to write the data to

        The function handles both text and binary destinations appropriately:
        - For text destinations (TextIOBase), it decodes the binary data from PostgreSQL
        - For binary destinations, it passes the data through unchanged
        """
        # psycopg3 returns binary data that needs to be decoded for text destinations
        is_text = isinstance(destination, TextIOBase)

        # Use the psycopg3 copy context manager
        with cursor.copy(sql, params) as copy:
            # Read data in chunks until there's no more
            while True:
                data = copy.read()
                if not data:
                    break

                # Decode the data if necessary and write to the destination
                if is_text:
                    # For text destinations, we need to decode to str
                    text_dest = typing.cast("typing.TextIO", destination)
                    # Handle both bytes and memoryview objects
                    if isinstance(data, memoryview):
                        data = data.tobytes()
                    text_dest.write(data.decode("utf-8"))
                else:
                    # For binary destinations, we keep as bytes
                    binary_dest = typing.cast("typing.BinaryIO", destination)
                    # Handle both bytes and memoryview objects
                    if isinstance(data, memoryview):
                        data = data.tobytes()
                    binary_dest.write(data)

    def match_placeholders(options: str, params: typing.Sequence[object]) -> str:
        """Write COPY options the way psycopg 3 will read them.

        It only treats `%` specially when there are parameters. The query
        before the options is left exactly as Django compiled it.

        Args:
            options: SQL with every `%` doubled.
            params: The parameters of the whole statement.

        Returns:
            The options, ready to append to the statement.

        Examples:
            >>> match_placeholders("NULL '%%'", ())
            "NULL '%'"
        """
        return options if params else options.replace("%%", "%")

    def copy_from(cursor: CursorProtocol, sql: str, source: FileObj) -> None:
        """Copy data from a file-like object to the database using psycopg3.

        Args:
            cursor: A psycopg3 cursor object
            sql: SQL COPY statement string
            source: A file-like object to read the data from

        The function reads data from the source in chunks and writes it to
        the database using the psycopg3 copy protocol.
        """
        # Use the psycopg3 copy context manager
        with cursor.copy(sql) as copy:
            # Read data in chunks and write to the database
            while True:
                data = source.read(BUFFER_SIZE)
                if not data:
                    break
                copy.write(data)

except ImportError:
    # Fall back to psycopg2 if psycopg3 is not available
    from psycopg2.extensions import adapt

    def copy_to(
        cursor: CursorProtocol,
        sql: str,
        params: typing.Sequence[object],
        destination: typing.TextIO | typing.BinaryIO,
    ) -> None:
        """Copy data from the database to a file-like object using psycopg2.

        Args:
            cursor: A psycopg2 cursor object
            sql: SQL query string with placeholders
            params: Parameters for the SQL query
            destination: A file-like object to write the data to

        The function adapts the parameters to SQL syntax and inlines them into the query,
        then uses psycopg2's copy_expert method to execute the COPY operation.
        """
        # psycopg2 requires parameters to be adapted and inlined into the SQL
        adapted_params = tuple(adapt(p) for p in params)
        # Without the connection, psycopg2 assumes Latin-1 for text, which
        # silently garbles anything else.
        for adapted in adapted_params:
            if hasattr(adapted, "prepare"):
                adapted.prepare(cursor.connection)
        inlined_sql = sql % adapted_params

        # Use psycopg2's copy_expert method
        cursor.copy_expert(inlined_sql, destination)

    def match_placeholders(options: str, params: typing.Sequence[object]) -> str:
        """Write COPY options the way psycopg 2 will read them.

        `copy_to` always fills in parameters, so `%` stays doubled.

        Args:
            options: SQL with every `%` doubled.
            params: The parameters of the whole statement.

        Returns:
            The options unchanged.

        Examples:
            >>> match_placeholders("NULL '%%'", ())  # doctest: +SKIP
            "NULL '%%'"
        """
        return options

    def copy_from(
        cursor: CursorProtocol,
        sql: str,
        source: typing.TextIO | typing.BinaryIO,
    ) -> None:
        """Copy data from a file-like object to the database using psycopg2.

        Args:
            cursor: A psycopg2 cursor object
            sql: SQL COPY statement string
            source: A file-like object to read the data from

        The function uses psycopg2's copy_expert method to execute the COPY operation.
        """
        # Use psycopg2's copy_expert method
        cursor.copy_expert(sql, source)
