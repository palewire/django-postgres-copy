"""Quoting for the SQL this library writes by hand."""

import re
import typing

from django.db.backends.base.base import BaseDatabaseWrapper

if typing.TYPE_CHECKING:
    from django.db.backends.postgresql.operations import DatabaseOperations

# PostgreSQL also allows `$` after the first character of a bare name.
PLAIN_NAME = re.compile(r"[^\W\d][\w$]*")
QUOTED_NAME = re.compile(r'"(?:[^"]|"")+"')
# One item of a comma-separated list. Commas inside double quotes do not split.
LIST_ITEM = re.compile(r'(?:"(?:[^"]|"")*"|[^,])+')


def escape_name(name: str) -> str:
    """Make a name safe to place between double quotes.

    Args:
        name: A column or table name.

    Returns:
        The name with its double quotes doubled.

    Examples:
        >>> escape_name('a"b')
        'a""b'
    """
    return name.replace('"', '""')


def quote_name(name: str) -> str:
    """Quote a column or table name, keeping its exact spelling.

    Args:
        name: A column or table name.

    Returns:
        The quoted name.

    Examples:
        >>> quote_name("Name")
        '"Name"'
    """
    return f'"{escape_name(name)}"'


def column_list(columns: object) -> str:
    """Write the column list of an option such as FORCE QUOTE.

    Plain names are left bare, so PostgreSQL matches them in any letter case,
    as it always has. Already quoted names are kept. Anything else is quoted.

    Args:
        columns: A list of names, or one comma-separated string.

    Returns:
        The names, safe to place in SQL.

    Examples:
        >>> column_list('NAME, "Dt"')
        'NAME, "Dt"'
    """
    if isinstance(columns, str):
        names: list[object] = list(LIST_ITEM.findall(columns))
    elif isinstance(columns, typing.Iterable):
        names = list(columns)
    else:
        names = [columns]
    safe = []
    for raw in names:
        name = str(raw).strip()
        if PLAIN_NAME.fullmatch(name) or QUOTED_NAME.fullmatch(name):
            safe.append(name)
        else:
            safe.append(quote_name(name))
    return ", ".join(safe)


def quote_literal(connection: BaseDatabaseWrapper, value: object) -> str:
    """Quote a value as a SQL string, using the database driver.

    Args:
        connection: The database connection.
        value: The value. It is converted to text.

    Returns:
        The quoted string.

    Examples:
        >>> quote_literal(connection, "O'B")  # doctest: +SKIP
        "'O''B'"
    """
    ops = typing.cast("DatabaseOperations", connection.ops)
    return str(ops.compose_sql("%s", [str(value)]))
