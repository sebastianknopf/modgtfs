"""Base class and definition of the actions of a mod."""
import logging
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

LOGGER = logging.getLogger(__name__)

# options of the actions in OPTION_ACTIONS with their default values
DEFAULT_OPTIONS: Mapping[str, bool] = {
    "create_entity_if_not_exists": False,
    "create_column_if_not_exists": False,
    "remove_column_if_null_or_empty": False,
    "remove_entity_if_empty": False,
}
OPTION_ACTIONS = frozenset({"ADD", "UPDATE", "REMOVE"})

# options of the RETAIN action with their default values
RETAIN_OPTIONS: Mapping[str, bool] = {
    "remove_entity_if_empty": DEFAULT_OPTIONS["remove_entity_if_empty"],
}

# options of the COMBINE action with their default values
COMBINE_OPTIONS: Mapping[str, bool] = {
    "combine_calendar_data": True,
    "combine_shape_data": True,
    "remap_colliding_ids": True,
}


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def table_columns(database: sqlite3.Connection, table: str) -> list[str]:
    """Columns of the table, empty if the table does not exist."""
    return [row[0] for row in database.execute("SELECT name FROM pragma_table_info(?)", (table,))]


def select_texts(existing: list[str], columns: Sequence[str]) -> str:
    """SQL expressions of the columns as texts, missing values and columns being empty."""
    return ", ".join(
        f"COALESCE(CAST({quote_identifier(column)} AS TEXT), '')" if column in existing else "''"
        for column in columns
    )


def entity_rows(
    database: sqlite3.Connection, entity: str, columns: Sequence[str], order_by: str = ""
) -> Iterator[tuple[str, ...]]:
    """Rows of the columns of an entity as texts, nothing if the entity does not exist."""
    table = "gtfs_" + entity
    existing = table_columns(database, table)
    if existing:
        order = f" ORDER BY {order_by}" if order_by else ""
        yield from database.execute(f"SELECT {select_texts(existing, columns)} FROM {quote_identifier(table)}{order}")


@dataclass(frozen=True)
class ActionDefinition:
    """One validated entry of the actions list of a mod file."""

    id: str
    action: str
    entity: str = ""
    values: Mapping[str, str] = field(default_factory=dict)
    match: Mapping[str, str] = field(default_factory=dict)
    options: Mapping[str, bool] = field(default_factory=dict)
    
    # parameters of the COMBINE action
    filename: Path | None = None
    identification: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


class BaseAction(ABC):
    """Base class of the action implementations.

    Implementations raise ValueError in __init__ to reject a definition before any mod is executed, and in apply
    if the action cannot be applied to the feed.
    """

    # all actions of a combinable type within a mod are performed as one action, in place of the first of them
    combinable: ClassVar[bool] = False

    def __init__(self, definition: ActionDefinition) -> None:
        self.definition = definition
        self.combined_actions: list[BaseAction] = [self]

    def combine(self, action: "BaseAction") -> None:
        """Let apply of this action perform another action of the same combinable type too."""
        self.combined_actions.append(action)

    @abstractmethod
    def apply(self, database: sqlite3.Connection) -> None:
        """Apply the action to the gtfs_ tables of the database."""

    @property
    def table(self) -> str:
        """Unquoted name of the table of the entity."""
        return "gtfs_" + self.definition.entity

    def option(self, name: str) -> bool:
        return self.definition.options.get(name, {**DEFAULT_OPTIONS, **COMBINE_OPTIONS}[name])

    def columns(self, database: sqlite3.Connection) -> list[str]:
        """Columns of the entity, empty if the entity does not exist."""
        return table_columns(database, self.table)

    def ensure_entity(self, database: sqlite3.Connection) -> None:
        """Create a missing entity with the columns in values if create_entity_if_not_exists is set, fail otherwise."""
        if self.columns(database):
            return

        entity, values = self.definition.entity, self.definition.values
        if not self.option("create_entity_if_not_exists"):
            raise ValueError(f"unknown entity {entity}")
        
        if not values:
            raise ValueError(f"cannot create entity {entity} without values")
        
        # the entity becomes a file name of the output feed
        if "/" in entity or "\\" in entity:
            raise ValueError(f"invalid entity name {entity}")

        LOGGER.debug("creating entity %s", entity)
        
        columns = ", ".join(f"{quote_identifier(name)} TEXT" for name in values)
        database.execute(f"CREATE TABLE {quote_identifier(self.table)} ({columns})")

    def ensure_columns(self, database: sqlite3.Connection, columns: Iterable[str] | None = None) -> None:
        """Add missing columns if create_column_if_not_exists is set, fail otherwise.

        The columns default to those in values. A missing entity is handled by ensure_entity first.
        """
        self.ensure_entity(database)

        # SQLite ignores the case of ASCII letters in column names
        existing = {name.encode().lower() for name in self.columns(database)}
        required = self.definition.values if columns is None else columns
        missing = [name for name in required if name.encode().lower() not in existing]
        if missing and not self.option("create_column_if_not_exists"):
            raise ValueError(f"unknown column {', '.join(missing)} of entity {self.definition.entity}")

        for name in missing:
            LOGGER.debug("adding column %s to entity %s", name, self.definition.entity)
            database.execute(
                f"ALTER TABLE {quote_identifier(self.table)} ADD COLUMN {quote_identifier(name)} TEXT"
            )

    def match_condition(self) -> tuple[str, list[str]]:
        """SQL condition and its parameters selecting the rows of match, every row if there is no match.

        All columns must match, * is a wildcard and NULL is treated as empty text. The columns must exist,
        see ensure_columns.
        """
        match = self.definition.match
        condition = " AND ".join(f"COALESCE({quote_identifier(name)}, '') GLOB ?" for name in match)
        # only * is a wildcard, so the other special characters of GLOB need to be escaped
        patterns = [value.replace("[", "[[]").replace("?", "[?]") for value in match.values()]

        return condition or "1", patterns

    def remove_empty_columns(self, database: sqlite3.Connection) -> None:
        """Delete all columns being NULL or empty in every row if remove_column_if_null_or_empty is set.

        Tables without rows are left unchanged, and the last column of a table is always kept.
        """
        if not self.option("remove_column_if_null_or_empty") or not self._has_rows(database):
            return

        table = quote_identifier(self.table)
        columns = self.columns(database)
        remaining = len(columns)
        for name in columns:
            column = quote_identifier(name)
            used = database.execute(
                f"SELECT 1 FROM {table} WHERE {column} IS NOT NULL AND {column} != '' LIMIT 1"
            ).fetchone()
            
            if not used and remaining > 1:
                LOGGER.debug("removing empty column %s from entity %s", name, self.definition.entity)
                database.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
                remaining -= 1

    def remove_empty_entity(self, database: sqlite3.Connection) -> None:
        """Delete the table of the entity if it has no rows and remove_entity_if_empty is set."""
        if not self.option("remove_entity_if_empty") or not self.columns(database) or self._has_rows(database):
            return

        LOGGER.debug("removing empty entity %s", self.definition.entity)
        database.execute(f"DROP TABLE {quote_identifier(self.table)}")

    def _has_rows(self, database: sqlite3.Connection) -> bool:
        if not self.columns(database):
            return False

        return database.execute(f"SELECT 1 FROM {quote_identifier(self.table)} LIMIT 1").fetchone() is not None
