"""Django managers and querysets that add COPY support."""

import logging
import typing

from django.db import (
    DatabaseError,
    connection,
    connections,
    models,
    router,
    transaction,
)
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.transaction import TransactionManagementError

from .copy_from import CopyMapping
from .copy_to import CopyToQuery
from .quoting import column_list, quote_literal
from .upsert import check_drop_options

if typing.TYPE_CHECKING:
    from django.db.models.fields import Field

logger = logging.getLogger(__name__)


class ToggleableField(typing.Protocol):
    """A model field whose constraint and index flags can be switched."""

    db_constraint: bool
    db_index: bool


class ConstraintQuerySet(models.QuerySet[models.Model]):
    """Utilities for temporarily dropping and restoring constraints and indexes."""

    # The `Meta.indexes` names that `drop_indexes` found, so that restoring does
    # not create one the table never had. None if nothing was dropped here.
    dropped_indexes: set[str] | None = None

    @property
    def constrained_fields(self) -> list["Field[object, object]"]:
        """Return the model's fields with db_constraint set to True.

        Returns:
            The list of constrained fields.
        """
        return [
            f for f in self.model._meta.fields if getattr(f, "db_constraint", False)
        ]

    @property
    def indexed_fields(self) -> list["Field[object, object]"]:
        """Return the model's fields with db_index set to True.

        Returns:
            The list of indexed fields.
        """
        return [f for f in self.model._meta.fields if getattr(f, "db_index", False)]

    @property
    def schema_connection(self) -> BaseDatabaseWrapper:
        """Return the connection whose schema should be changed.

        Returns:
            The connection chosen with `using`, or the model's write database.
        """
        return connections[
            getattr(self, "_db", None) or router.db_for_write(self.model)
        ]

    def edit_schema(
        self,
        schema_editor: BaseDatabaseSchemaEditor,
        method_name: str,
        args: tuple[object, ...],
    ) -> None:
        """Remove part of the schema, skipping it if that fails.

        This allows for the add and drop methods to be run frequently and without fear.

        Args:
            schema_editor: The schema editor to call.
            method_name: The name of the schema editor method to run.
            args: The positional arguments to pass to that method.
        """
        try:
            # The savepoint keeps a skipped error from spoiling the transaction.
            with transaction.atomic(using=schema_editor.connection.alias):
                getattr(schema_editor, method_name)(*args)
        except (DatabaseError, NotImplementedError, ValueError):
            logger.debug("Edit of %s.%s failed. Skipped", schema_editor, method_name)

    def restore_schema(
        self,
        schema_editor: BaseDatabaseSchemaEditor,
        method_name: str,
        args: tuple[object, ...],
    ) -> None:
        """Put part of the schema back. Errors from the database are raised.

        Args:
            schema_editor: The schema editor to call.
            method_name: The name of the schema editor method to run.
            args: The positional arguments to pass to that method.

        Examples:
            >>> queryset.restore_schema(editor, "add_index", args)  # doctest: +SKIP
        """
        getattr(schema_editor, method_name)(*args)

    def exists_in_database(
        self, kind: typing.Literal["unique", "index", "foreign_key"], columns: list[str]
    ) -> bool:
        """Check whether the table already has a rule or index on some columns.

        A drop that fails is skipped, so what it targeted is still there and
        must not be created a second time.

        Args:
            kind: "unique", "index" or "foreign_key".
            columns: The database column names, in order.

        Returns:
            True if it is there. Anything listed in `Meta.indexes` or
            `Meta.constraints` does not count, because it is handled by name.

        Examples:
            >>> queryset.exists_in_database("unique", ["name"])  # doctest: +SKIP
        """
        meta = self.model._meta
        declared = {item.name for item in [*meta.indexes, *meta.constraints]}
        with self.schema_connection.cursor() as cursor:
            found = self.schema_connection.introspection.get_constraints(
                cursor, self.model._meta.db_table
            )
        details: typing.Mapping[str, typing.Mapping[str, object]] = found
        return any(
            info[kind] and info["columns"] == columns and name not in declared
            for name, info in details.items()
        )

    def missing_together(
        self,
        kind: typing.Literal["unique", "index", "foreign_key"],
        groups: typing.Iterable[typing.Sequence[str]],
    ) -> list[typing.Sequence[str]]:
        """Pick the multi-column rules or indexes that the table lacks.

        Args:
            kind: "unique" or "index".
            groups: Groups of field names, as in `unique_together`.

        Returns:
            The groups that are not in the database.

        Examples:
            >>> queryset.missing_together("unique", [("a", "b")])  # doctest: +SKIP
        """
        get_field = self.model._meta.get_field
        return [
            group
            for group in groups
            if not self.exists_in_database(
                kind, [getattr(get_field(name), "column", name) for name in group]
            )
        ]

    def index_names(self) -> set[str]:
        """List the names of the indexes and constraints on the table.

        Returns:
            The names.

        Examples:
            >>> queryset.index_names()  # doctest: +SKIP
        """
        with self.schema_connection.cursor() as cursor:
            return set(
                self.schema_connection.introspection.get_constraints(
                    cursor, self.model._meta.db_table
                )
            )

    def drop_constraints(self) -> None:
        """Drop constraints on the model and its fields."""
        logger.debug("Dropping constraints from %s", self.model.__name__)
        with self.schema_connection.schema_editor() as schema_editor:
            # Remove any "unique_together" constraints
            # NOTE: "unique_together" may be deprecated in the future
            if getattr(self.model._meta, "unique_together", False):
                logger.debug(
                    "Dropping unique_together of %s", self.model._meta.unique_together
                )
                args = (self.model, self.model._meta.unique_together, ())
                self.edit_schema(schema_editor, "alter_unique_together", args)

            # Remove any field constraints
            for field in self.constrained_fields:
                logger.debug("Dropping constraints from %s", field)
                field_copy = typing.cast("ToggleableField", field.__copy__())
                field_copy.db_constraint = False
                args = (self.model, field, field_copy)
                self.edit_schema(schema_editor, "alter_field", args)

    def drop_indexes(self) -> None:
        """Drop indexes on the model and its fields."""
        logger.debug("Dropping indexes from %s", self.model.__name__)
        with self.schema_connection.schema_editor() as schema_editor:
            # Remove any field indexes
            for field in self.indexed_fields:
                logger.debug("Dropping index from %s", field)
                field_copy = typing.cast("ToggleableField", field.__copy__())
                field_copy.db_index = False
                args = (self.model, field, field_copy)
                self.edit_schema(schema_editor, "alter_field", args)

            # Remove the indexes declared in Meta.indexes
            present = self.index_names()
            # Kept until restored, so dropping twice forgets nothing.
            if self.dropped_indexes is None:
                self.dropped_indexes = set()
            for index in self.model._meta.indexes:
                if index.name in present:
                    logger.debug("Dropping index %s", index.name)
                    self.dropped_indexes.add(index.name)
                    args = (self.model, index)
                    self.edit_schema(schema_editor, "remove_index", args)

    def restore_constraints(self) -> None:
        """Restore constraints on the model and its fields.

        Errors from the database are raised.
        """
        logger.debug("Adding constraints to %s", self.model.__name__)
        with self.schema_connection.schema_editor() as schema_editor:
            # Add any "unique_together" constraints from the database
            # NOTE: "unique_together" may be deprecated in the future
            missing = self.missing_together("unique", self.model._meta.unique_together)
            if missing:
                logger.debug("Adding unique_together of %s", missing)
                args = (self.model, (), missing)
                self.restore_schema(schema_editor, "alter_unique_together", args)

            # Add any constraints to the fields
            for field in self.constrained_fields:
                column = getattr(field, "column", field.name)
                if self.exists_in_database("foreign_key", [column]):
                    continue
                logger.debug("Adding constraints to %s", field)
                field_copy = typing.cast("ToggleableField", field.__copy__())
                field_copy.db_constraint = False
                args = (self.model, field_copy, field)
                self.restore_schema(schema_editor, "alter_field", args)

    def restore_indexes(self) -> None:
        """Restore indexes on the model and its fields.

        Errors from the database are raised.
        """
        logger.debug("Adding indexes to %s", self.model.__name__)
        with self.schema_connection.schema_editor() as schema_editor:
            # Add any indexes to the fields
            for field in self.indexed_fields:
                column = getattr(field, "column", field.name)
                if self.exists_in_database("index", [column]):
                    continue
                logger.debug("Restoring index to %s", field)
                field_copy = typing.cast("ToggleableField", field.__copy__())
                field_copy.db_index = False
                args = (self.model, field_copy, field)
                self.restore_schema(schema_editor, "alter_field", args)

            # Add back the indexes declared in Meta.indexes
            present = self.index_names()
            for index in self.model._meta.indexes:
                wanted = (
                    self.dropped_indexes is None or index.name in self.dropped_indexes
                )
                if wanted and index.name not in present:
                    logger.debug("Restoring index %s", index.name)
                    self.restore_schema(schema_editor, "add_index", (self.model, index))
            self.dropped_indexes = None


class CopyQuerySet(ConstraintQuerySet):
    """Subclass of QuerySet that adds from_csv and to_csv methods."""

    def from_csv(
        self,
        csv_path: str | typing.BinaryIO | typing.TextIO,
        mapping: dict[str, str] | None = None,
        drop_constraints: bool = False,
        drop_indexes: bool = False,
        silent: bool = True,
        **kwargs: object,
    ) -> int:
        """Copy CSV file from the provided path to the current model.

        Args:
            csv_path: A path to a CSV file or an open file object.
            mapping: A dictionary of model field names to CSV header names.
            drop_constraints: Whether to drop constraints during the load and
                restore them afterward. This can speed up large loads.
            drop_indexes: Whether to drop indexes during the load and restore
                them afterward.
            silent: Whether to suppress status messages.
            **kwargs: Extra options passed to `CopyMapping`.

        If the load fails, for instance on a duplicate value, the error is raised
        and nothing changes.

        Returns:
            The number of rows inserted or updated.

        Raises:
            TransactionManagementError: If constraints or indexes would be
                dropped inside a transaction block.
        """
        check_drop_options(drop_constraints, drop_indexes, kwargs)

        # Dropping constraints or indices will fail with an opaque error for all but
        # very trivial databases which wouldn't benefit from this optimization anyway.
        # So, we prevent the user from even trying to avoid confusion.
        if drop_constraints or drop_indexes:
            try:
                connection.validate_no_atomic_block()
            except TransactionManagementError as err:
                raise TransactionManagementError(
                    "You are attempting to drop constraints or "
                    "indexes inside a transaction block, which is "
                    "very likely to fail.  If it doesn't fail, you "
                    "wouldn't gain any significant benefit from it "
                    "anyway.  Either remove the transaction block, or set "
                    "drop_constraints=False and drop_indexes=False."
                ) from err

        # Create a mapping dictionary if none was provided
        mapping_dict = mapping if mapping is not None else {}

        # Load into the database chosen with `using()` or `db_manager()`, unless
        # the `using` argument names another.
        chosen = getattr(self, "_db", None)
        if chosen and kwargs.get("using") is None:
            kwargs["using"] = chosen

        # Create the CopyMapping object
        copy_mapping = CopyMapping(
            self.model,
            csv_path,
            mapping_dict,
            **typing.cast("dict[str, typing.Any]", kwargs),
        )

        # One transaction, so a failed load leaves the rows, constraints and
        # indexes as they were.
        queryset = typing.cast("CopyQuerySet", self.using(copy_mapping.using))
        with transaction.atomic(using=copy_mapping.using):
            if drop_constraints:
                queryset.drop_constraints()
            if drop_indexes:
                queryset.drop_indexes()

            insert_count = copy_mapping.save(silent=silent)

            # PostgreSQL will not alter a table while foreign key checks are
            # still waiting, so run them now.
            if drop_constraints or drop_indexes:
                queryset.schema_connection.check_constraints()

            if drop_constraints:
                queryset.restore_constraints()
            if drop_indexes:
                queryset.restore_indexes()

        return insert_count

    def to_csv(
        self,
        csv_path: str | typing.BinaryIO | None = None,
        *fields: str,
        **kwargs: object,
    ) -> bytes | None:
        """Copy current QuerySet to CSV at provided path or file-like object.

        Args:
            csv_path: A path or file-like object to write to. If None, the
                CSV is returned as bytes.
            *fields: The names of the fields to include, in order.
            **kwargs: COPY options such as delimiter, header, null, quote,
                force_quote, encoding and escape.

        Returns:
            The CSV as bytes if no csv_path was given, otherwise None.
        """
        query = typing.cast("CopyToQuery", self.query.chain(CopyToQuery))

        # Get fields
        query.copy_to_fields = fields

        def literal(value: object) -> str:
            """Quote an option. COPY TO takes parameters, so `%` is doubled.

            Args:
                value: The option's value.

            Returns:
                The quoted string.

            Examples:
                >>> literal("%")  # doctest: +SKIP
                "'%%'"
            """
            return quote_literal(connections[self.db], value).replace("%", "%%")

        # Delimiter
        query.copy_to_delimiter = f"DELIMITER {literal(kwargs.get('delimiter', ','))}"

        # Header
        with_header = kwargs.get("header", True)
        query.copy_to_header = "HEADER" if with_header else ""

        # Null string
        null_string = kwargs.get("null")
        query.copy_to_null_string = (
            f"NULL {literal(null_string)}" if null_string else ""
        )

        # Quote character
        quote_char = kwargs.get("quote")
        query.copy_to_quote_char = f"QUOTE {literal(quote_char)}" if quote_char else ""

        # Force quote on columns
        force_quote = kwargs.get("force_quote")
        if force_quote is True or force_quote == "*":
            query.copy_to_force_quote = "FORCE QUOTE *"
        elif force_quote:
            names = column_list(force_quote)
            escaped = names.replace("%", "%%")
            query.copy_to_force_quote = f"FORCE QUOTE {escaped}"
        else:
            query.copy_to_force_quote = ""

        # Encoding
        set_encoding = kwargs.get("encoding")
        query.copy_to_encoding = (
            f"ENCODING {literal(set_encoding)}" if set_encoding else ""
        )

        # Escape character
        escape_char = kwargs.get("escape")
        query.copy_to_escape = f"ESCAPE {literal(escape_char)}" if escape_char else ""

        # Run the query
        compiler = query.get_compiler(self.db, connection=connections[self.db])
        data = compiler.execute_sql(csv_path)

        # If no csv_path is provided, then the query will come back as bytes.
        if csv_path is None and isinstance(data, bytes):
            # So return that.
            return data

        # Otherwise return None
        return None


CopyManager = models.Manager.from_queryset(CopyQuerySet)
