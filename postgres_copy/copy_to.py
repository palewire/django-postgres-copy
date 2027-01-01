"""Handlers for working with PostgreSQL's COPY TO command."""

import logging
import pathlib
import typing
from io import BytesIO

from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.models.sql.compiler import SQLCompiler
from django.db.models.sql.query import Query

from .psycopg_compat import copy_to, match_placeholders

if typing.TYPE_CHECKING:
    from django.db.backends.base.base import BaseDatabaseWrapper
    from django.db.models.expressions import BaseExpression

logger = logging.getLogger(__name__)

# Django's `execute_sql` has several return types depending on its arguments.
# This override returns bytes or None, so it needs a return type that fits them all.
ExecuteSqlResult: typing.TypeAlias = typing.Any


class CopyToQuery(Query):
    """Represents a "copy to" SQL query."""

    copy_to_fields: typing.Sequence[str] = ()
    copy_to_delimiter: str = ""
    copy_to_header: str = ""
    copy_to_null_string: str = ""
    copy_to_quote_char: str = ""
    copy_to_force_quote: str = ""
    copy_to_encoding: str = ""
    copy_to_escape: str = ""

    def get_compiler(
        self,
        using: str | None = None,
        connection: object | None = None,
        elide_empty: bool = True,
    ) -> "SQLCopyToCompiler":
        """Return a SQLCopyToCompiler object.

        Args:
            using: The name of the database alias.
            connection: The database connection.
            elide_empty: Passed along for compatibility with Django.

        Returns:
            A compiler for the COPY TO query.
        """
        if connection is None:
            connection = connections[using or DEFAULT_DB_ALIAS]
        return SQLCopyToCompiler(
            self, typing.cast("BaseDatabaseWrapper", connection), using, elide_empty
        )


class SQLCopyToCompiler(SQLCompiler):
    """Custom SQL compiler for creating a COPY TO query (postgres backend only)."""

    @property
    def copy_query(self) -> CopyToQuery:
        """Return the query, typed as a CopyToQuery.

        Returns:
            The compiler's query.
        """
        return typing.cast("CopyToQuery", self.query)

    def setup_query(self, with_col_aliases: bool = False) -> None:
        """Extend the default SQLCompiler.setup_query to re-order items in select.

        Args:
            with_col_aliases: Passed through to `SQLCompiler.setup_query`.
        """
        super().setup_query(with_col_aliases=with_col_aliases)
        # With psycopg2, GeoDjango selects geometry as raw bytes, which cannot
        # be loaded back. Select it as the database writes it instead.
        self.select = [
            (column, self._as_stored(column, compiled), alias)
            for column, compiled, alias in self.select
        ]
        if self.copy_query.copy_to_fields:
            self.select = []
            for field in self.copy_query.copy_to_fields:
                # raises error if field is not available
                expression = self.query.resolve_ref(field)
                selection = (
                    expression,
                    self.compile(expression),
                    field if field in self.query.annotations else None,
                )
                self.select.append(selection)

    def _as_stored(
        self,
        column: "BaseExpression",
        compiled: tuple[str, typing.Sequence[object]],
    ) -> tuple[str, typing.Sequence[object]]:
        """Select a geometry column without GeoDjango's conversion to bytes.

        Args:
            column: The expression being selected.
            compiled: The SQL and parameters Django chose for it.

        Returns:
            The SQL and parameters to use.

        Examples:
            >>> compiler._as_stored(column, compiled)  # doctest: +SKIP
        """
        if not hasattr(getattr(column, "output_field", None), "geom_type"):
            return compiled
        try:
            sql, params = self.compile(column)
        except (EmptyResultSet, FullResultSet):
            # Django already chose a stand-in, such as NULL.
            return compiled
        return str(sql), params

    def execute_sql(
        self,
        csv_path_or_obj: object = None,
        *args: object,
        **kwargs: object,
    ) -> ExecuteSqlResult:
        """Run the COPY TO query.

        Args:
            csv_path_or_obj: A path or file-like object to write to. If None,
                the output is returned as bytes.
            *args: Ignored. Accepted for compatibility with Django.
            **kwargs: Ignored. Accepted for compatibility with Django.

        Returns:
            The CSV as bytes if no destination was given, otherwise None.
        """
        logger.debug("Copying data to %s", csv_path_or_obj)

        params = self.as_sql()[1]

        # use stdout to avoid file permission issues
        with connections[self.using or DEFAULT_DB_ALIAS].cursor() as c:
            # grab the SELECT query
            select_sql = self.as_sql()[0]
            # then the COPY TO query
            copy_to_sql = (
                f"COPY ({select_sql}) TO STDOUT "
                + match_placeholders(self.copy_query.copy_to_delimiter, params)
                + " CSV"
            )
            # Optional extras
            options_list = [
                self.copy_query.copy_to_header,
                self.copy_query.copy_to_null_string,
                self.copy_query.copy_to_quote_char,
                self.copy_query.copy_to_force_quote,
                self.copy_query.copy_to_encoding,
                self.copy_query.copy_to_escape,
            ]
            options_sql = " ".join([o for o in options_list if o]).strip()
            if options_sql:
                copy_to_sql += " " + match_placeholders(options_sql, params)
            # then execute
            logger.debug(copy_to_sql)

            # If a file-like object was provided, write it out there.
            if hasattr(csv_path_or_obj, "write"):
                copy_to(
                    c.cursor,
                    copy_to_sql,
                    params,
                    typing.cast("typing.BinaryIO", csv_path_or_obj),
                )
                return None
            # If a file path was provided, write it out there.
            if csv_path_or_obj and isinstance(csv_path_or_obj, str):
                with pathlib.Path(csv_path_or_obj).open("wb") as stdout:
                    copy_to(c.cursor, copy_to_sql, params, stdout)
                    return None
            # If there's no csv_path, return the output as a string.
            else:
                stdout_buffer = BytesIO()
                copy_to(c.cursor, copy_to_sql, params, stdout_buffer)
                return stdout_buffer.getvalue()
