"""The REMOVE action of a mod."""
import logging
import sqlite3

from modgtfs.mods.base_action import BaseAction, quote_identifier

LOGGER = logging.getLogger(__name__)


class RemoveAction(BaseAction):
    """Remove the rows of the entity selected by match, or all rows if there is no match."""

    def apply(self, database: sqlite3.Connection) -> None:
        # there is nothing to remove from a missing entity, so there is no need to create it
        if not self.columns(database) and self.option("create_entity_if_not_exists"):
            self._warn_nothing_removed()
            return

        self.ensure_columns(database, self.definition.match)

        condition, parameters = self.match_condition()
        cursor = database.execute(f"DELETE FROM {quote_identifier(self.table)} WHERE {condition}", parameters)
        LOGGER.debug("removed %d rows from entity %s", cursor.rowcount, self.definition.entity)
        if cursor.rowcount == 0:
            self._warn_nothing_removed()

        self.remove_empty_columns(database)
        self.remove_empty_entity(database)

    def _warn_nothing_removed(self) -> None:
        LOGGER.warning("no matching rows removed from entity %s", self.definition.entity)
