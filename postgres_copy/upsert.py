"""Options for updating rows that already exist, named as in `bulk_create`."""

import dataclasses
import typing

from django.db.models import Field, Model, UniqueConstraint

from .quoting import quote_name

# The name the table being inserted into goes by, so that a table called
# "excluded" is not mistaken for PostgreSQL's EXCLUDED row.
TARGET = "upsert_target"


class ConflictOptions(typing.TypedDict, total=False):
    """The keyword options that turn a load into an upsert."""

    update_conflicts: bool
    update_fields: typing.Sequence[str] | None
    unique_fields: typing.Sequence[str] | None
    ignore_unchanged: bool


@dataclasses.dataclass(frozen=True)
class Upsert:
    """A checked request to update rows that collide with existing ones.

    Attributes:
        unique: The columns that identify an existing row.
        update: The columns to overwrite on that row.
        ignore_unchanged: Whether to leave identical rows untouched.
        nulls_match: Whether a unique rule treats two nulls as equal.
    """

    unique: tuple[str, ...]
    update: tuple[str, ...]
    ignore_unchanged: bool = False
    nulls_match: bool = False

    @classmethod
    def from_options(
        cls,
        model: type[Model],
        options: ConflictOptions,
        loaded: typing.Iterable[str],
        ignore_conflicts: bool,
    ) -> "Upsert | None":
        """Check the options and turn field names into columns.

        Args:
            model: The model being loaded.
            options: The keyword options.
            loaded: The names of the fields the load provides values for.
            ignore_conflicts: Whether conflicting rows should be skipped.

        Returns:
            The upsert, or None for an ordinary load.

        Raises:
            TypeError: If an option is not recognized.
            ValueError: If the options do not fit together.

        Examples:
            >>> Upsert.from_options(Person, {}, ["name"], False)  # doctest: +SKIP
        """
        unknown = set(options) - set(ConflictOptions.__annotations__)
        if unknown:
            raise TypeError(f"Unexpected options: {', '.join(sorted(unknown))}")
        unique_names = options.get("unique_fields")
        update_names = options.get("update_fields")
        ignore_unchanged = options.get("ignore_unchanged", False)
        if not bool(options.get("update_conflicts")):
            if bool(unique_names) or bool(update_names) or bool(ignore_unchanged):
                raise ValueError(
                    "unique_fields, update_fields and ignore_unchanged "
                    "require update_conflicts=True."
                )
            return None
        if ignore_conflicts:
            raise ValueError(
                "ignore_conflicts and update_conflicts are mutually exclusive."
            )
        if (
            unique_names is None
            or update_names is None
            or len(unique_names) == 0
            or len(update_names) == 0
        ):
            raise ValueError(
                "update_conflicts requires both unique_fields and update_fields."
            )

        unique = cls._fields(model, unique_names)
        update = cls._fields(model, update_names)
        if any(field.primary_key or field in model._meta.pk_fields for field in update):
            raise ValueError("update_fields cannot include the primary key.")

        # A column the load does not provide would be overwritten with its
        # default or null.
        provided = {field.column for field in cls._fields(model, loaded)}
        missing = [f.name for f in [*unique, *update] if f.column not in provided]
        if missing:
            raise ValueError(
                "These fields must come from the CSV or static_mapping: "
                + ", ".join(missing)
            )
        return cls(
            tuple(str(field.column) for field in unique),
            tuple(str(field.column) for field in update),
            ignore_unchanged,
            cls._nulls_match(model, {str(field.column) for field in unique}),
        )

    @classmethod
    def _nulls_match(cls, model: type[Model], columns: set[str]) -> bool:
        """Check whether the rule being targeted treats two nulls as equal.

        Args:
            model: The model being loaded.
            columns: The unique columns of the upsert.

        Returns:
            True if an unconditional rule on exactly those columns says so.

        Examples:
            >>> Upsert._nulls_match(Person, {"email"})  # doctest: +SKIP
        """
        return any(
            isinstance(rule, UniqueConstraint)
            and rule.nulls_distinct is False
            and rule.condition is None
            and {str(field.column) for field in cls._fields(model, rule.fields)}
            == columns
            for rule in model._meta.constraints
        )

    @staticmethod
    def _fields(model: type[Model], names: typing.Iterable[str]) -> list[Field]:
        """Look up the database fields behind some names.

        Django raises an error for a name the model does not have.

        Args:
            model: The model.
            names: Field names. "pk" stands for the primary key.

        Returns:
            The fields.

        Raises:
            ValueError: If a name is not a database column.

        Examples:
            >>> Upsert._fields(Person, ["pk"])  # doctest: +SKIP
        """
        if isinstance(names, str):
            raise ValueError("Give field names as a list, not a single string.")
        fields: list[Field] = []
        for name in names:
            if name == "pk":
                fields.extend(model._meta.pk_fields)
                continue
            field = model._meta.get_field(name)
            if (
                not isinstance(field, Field)
                or not field.concrete
                or bool(field.many_to_many)
            ):
                raise ValueError(f"{name} is not a database column.")
            fields.append(field)
        return fields

    def order_by(
        self, columns: typing.Sequence[str], from_csv: typing.Collection[str]
    ) -> str:
        """Sort incoming rows, so that concurrent loads lock rows in one order.

        Values from `static_mapping` are the same on every row, so they are
        left out.

        Args:
            columns: The columns being inserted, in the order they are selected.
            from_csv: The columns whose values come from the file.

        Returns:
            An ORDER BY clause using positions, or nothing.

        Examples:
            >>> Upsert(("b",), ("a",)).order_by(["a", "b"], ["a", "b"])
            ' ORDER BY 2'
        """
        positions = [
            str(columns.index(column) + 1)
            for column in self.unique
            if column in from_csv
        ]
        return f" ORDER BY {', '.join(positions)}" if len(positions) > 0 else ""

    def repeats_query(self, table: str, keys: typing.Sequence[str]) -> str:
        """Find a key that the file holds more than once.

        PostgreSQL reports this itself, except for rows that `ignore_unchanged`
        skips.

        Args:
            table: The quoted table holding the file.
            keys: The expressions for the unique columns read from the file.

        Returns:
            A query that returns a row if a key repeats.

        Examples:
            >>> Upsert(("a",), ("b",)).repeats_query('"t"', ['"a"'])
            'SELECT 1 FROM "t" WHERE ("a") IS NOT NULL GROUP BY "a" HAVING count(*) > 1 LIMIT 1'
        """
        # Written like the library's other statements: a fixed template, filled
        # with a table name and expressions the caller has already quoted.
        template = (
            "SELECT 1 FROM %(table)s%(where)s%(group)s HAVING count(*) > 1 LIMIT 1"
        )
        where = group = ""
        if len(keys) > 0:
            # Nulls never match each other, unless the rule says they do.
            if not self.nulls_match:
                present = " AND ".join(f"({key}) IS NOT NULL" for key in keys)
                where = f" WHERE {present}"
            group = f" GROUP BY {', '.join(keys)}"
        return template % {"table": table, "where": where, "group": group}

    def suffix(self) -> str:
        """Write the ON CONFLICT clause.

        Returns:
            The SQL, ending with a semicolon.

        Examples:
            >>> Upsert(("id",), ("name",)).suffix()
            ' ON CONFLICT ("id") DO UPDATE SET "name" = EXCLUDED."name";'
        """
        target = ", ".join(quote_name(column) for column in self.unique)
        updates = [quote_name(column) for column in self.update]
        values = ", ".join(f"{column} = EXCLUDED.{column}" for column in updates)
        sql = f" ON CONFLICT ({target}) DO UPDATE SET {values}"
        if self.ignore_unchanged:
            old = ", ".join(f"{TARGET}.{column}" for column in updates)
            new = ", ".join(f"EXCLUDED.{column}" for column in updates)
            sql += f" WHERE ({old}) IS DISTINCT FROM ({new})"
        return f"{sql};"


def drop_choices(
    drop_constraints: bool | None,
    drop_indexes: bool | None,
    options: typing.Mapping[str, object],
) -> tuple[bool, bool]:
    """Decide what a load should drop.

    Handling conflicts relies on the unique rules staying in place, so nothing
    is dropped unless asked for. Updating cannot work without them at all.

    Args:
        drop_constraints: The caller's choice, or None for the default.
        drop_indexes: The caller's choice, or None for the default.
        options: The other options given to the load.

    Returns:
        Whether to drop constraints, and whether to drop indexes.

    Raises:
        ValueError: If dropping is requested together with updating.

    Examples:
        >>> drop_choices(None, None, {"ignore_conflicts": True})
        (False, False)
    """
    if options.get("update_conflicts") and (
        bool(drop_constraints) or bool(drop_indexes)
    ):
        raise ValueError(
            "update_conflicts cannot be combined with drop_constraints=True "
            "or drop_indexes=True."
        )
    default = not (options.get("update_conflicts") or options.get("ignore_conflicts"))
    return (
        default if drop_constraints is None else drop_constraints,
        default if drop_indexes is None else drop_indexes,
    )
