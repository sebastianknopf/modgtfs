"""The UPDATE action of a mod."""
import logging
import sqlite3

from modgtfs.mods.base_action import BaseAction, quote_identifier

LOGGER = logging.getLogger(__name__)


class UpdateAction(BaseAction):
    """Set the given values in the rows of the entity selected by match, or in all rows if there is no match."""

    def apply(self, database: sqlite3.Connection) -> None:
        exists = bool(self.columns(database))
        self.ensure_columns(database)

        # a newly created entity has no rows to update, and it does not have the columns of match
        updated = 0
        if exists:
            self.ensure_columns(database, self.definition.match)

            values = self.definition.values
            assignments = ", ".join(f"{quote_identifier(name)} = ?" for name in values)
            condition, parameters = self.match_condition()
            cursor = database.execute(
                f"UPDATE {quote_identifier(self.table)} SET {assignments} WHERE {condition}",
                [*values.values(), *parameters],
            )
            updated = cursor.rowcount
            LOGGER.debug("updated %d rows of entity %s", updated, self.definition.entity)

        if updated == 0:
            LOGGER.warning("no matching rows updated in entity %s", self.definition.entity)

        self.remove_empty_columns(database)
        self.remove_empty_entity(database)
