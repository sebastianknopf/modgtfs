"""The UPDATE action of a mod."""
import logging
import sqlite3

from modgtfs.mods.base_action import ActionDefinition, BaseAction, quote_identifier, select_texts
from modgtfs.mods.expression import Template

LOGGER = logging.getLogger(__name__)


class UpdateAction(BaseAction):
    """Set the given values in the rows of the entity selected by match, or in all rows if there is no match.

    Values may contain Python expressions in braces, which refer to the columns of the row before the update.
    """

    def __init__(self, definition: ActionDefinition) -> None:
        super().__init__(definition)
        self.templates = {column: Template(value) for column, value in definition.values.items()}

    def apply(self, database: sqlite3.Connection) -> None:
        exists = bool(self.columns(database))
        self.ensure_columns(database)

        # a newly created entity has no rows to update, and it does not have the columns of match
        updated = 0
        if exists:
            self.ensure_columns(database, self.definition.match)

            updated = self._update(database)
            LOGGER.debug("updated %d rows of entity %s", updated, self.definition.entity)

        if updated == 0:
            LOGGER.warning("no matching rows updated in entity %s", self.definition.entity)

        self.remove_empty_columns(database)
        self.remove_empty_entity(database)

    def _update(self, database: sqlite3.Connection) -> int:
        """Update the rows within a single statement, evaluating expressions while SQLite processes them."""
        existing = self.columns(database)
        assignments, literals, errors = [], [], []
        for number, (column, template) in enumerate(self.templates.items()):
            if template.is_literal:
                assignments.append(f"{quote_identifier(column)} = ?")
                literals.append(template.render({}))
                
                continue

            unknown = [name for name in template.names if name not in existing]
            if unknown:
                raise ValueError(f"unknown column {', '.join(unknown)} of entity {self.definition.entity} "
                                 f"in value {template.text!r}")

            function = f"modgtfs_value_{number}"
            database.create_function(function, len(template.names), _sql_function(template, errors))
            arguments = select_texts(existing, template.names)
            assignments.append(f"{quote_identifier(column)} = {function}({arguments})")

        condition, parameters = self.match_condition()
        try:
            cursor = database.execute(
                f"UPDATE {quote_identifier(self.table)} SET {', '.join(assignments)} WHERE {condition}",
                [*literals, *parameters],
            )
        
        except sqlite3.OperationalError:
            # SQLite hides the errors of functions
            if errors:
                raise errors[0] from None
            
            raise

        return cursor.rowcount


def _sql_function(template: Template, errors: list[ValueError]):
    def evaluate(*values: str) -> str:
        try:
            return template.render(dict(zip(template.names, values)))
        except ValueError as exc:
            errors.append(exc)
            raise

    return evaluate
