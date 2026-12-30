"""The ADD action of a mod."""
import sqlite3

from modgtfs.mods.base_action import BaseAction, quote_identifier


class AddAction(BaseAction):
    """Add a row with the given values to the entity."""

    def apply(self, database: sqlite3.Connection) -> None:
        self.ensure_columns(database)

        values = self.definition.values
        columns = ", ".join(quote_identifier(name) for name in values)
        placeholders = ", ".join("?" for _ in values)
        database.execute(
            f"INSERT INTO {quote_identifier(self.table)} ({columns}) VALUES ({placeholders})",
            tuple(values.values()),
        )

        # the entity cannot be empty after adding a row, only columns may be left to clean up
        self.remove_empty_columns(database)
