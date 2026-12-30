"""The RETAIN action of a mod."""
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence

from modgtfs.gtfs.schema import SCHEMA, Column, Relation, find_columns, reference_names
from modgtfs.mods.base_action import ActionDefinition, BaseAction, quote_identifier

LOGGER = logging.getLogger(__name__)

# entities which can be retained, with their ID column
ENTITY_IDS = {"agency": "agency_id", "routes": "route_id"}
# relations of the columns whose values are needed by retained rows
CONTRIBUTING_RELATIONS = frozenset({Relation.IDENTIFIES, Relation.REFERS_TO, Relation.DESCRIBES})

Ids = defaultdict[str, set[str]]


class RetainAction(BaseAction):
    """Reduce the feed to the matched agencies and routes and everything related to them.

    All RETAIN actions of a mod are performed as one, retaining what any of them matches.
    """

    combinable = True

    def __init__(self, definition: ActionDefinition) -> None:
        if definition.entity not in ENTITY_IDS:
            raise ValueError(f"RETAIN supports the entities {', '.join(ENTITY_IDS)}, not {definition.entity}")

        super().__init__(definition)

    def apply(self, database: sqlite3.Connection) -> None:
        agencies, routes = self._select(database)

        used_ids = _used_ids(database)
        retained_ids = _related_ids(database, {"agency_id": agencies, "route_id": routes}, used_ids)
        _remove_unrelated(database, retained_ids, used_ids)

    def _select(self, database: sqlite3.Connection) -> tuple[set[str], set[str]]:
        """IDs of the agencies and routes to retain according to all combined actions."""
        matched: dict[str, list[str]] = {entity: [] for entity in ENTITY_IDS}
        for action in self.combined_actions:
            entity = action.definition.entity
            action.ensure_columns(database, action.definition.match)

            column = ENTITY_IDS[entity]
            selected = quote_identifier(column) if column in action.columns(database) else "''"
            condition, parameters = action.match_condition()
            rows = database.execute(
                f"SELECT {selected} FROM {quote_identifier(action.table)} WHERE {condition}", parameters
            ).fetchall()
            
            if not rows:
                LOGGER.warning("no matching rows retained from entity %s", entity)

            matched[entity].extend(row[0] or "" for row in rows)

        if not any(matched.values()):
            raise ValueError("nothing matches, the whole feed would be removed")

        agency_ids = [row[0] for row in _rows(database, "agency", ["agency_id"])]
        
        # a feed with a single agency may omit agency_id
        single_agency = len(agency_ids) == 1

        agencies = set(matched["agency"])
        routes = set(matched["routes"]) | {
            route for route, agency in _rows(database, "routes", ["route_id", "agency_id"])
            if (agency and agency in agencies) or (not agency and single_agency and agencies)
        }
        
        # the agencies of the retained routes are found by the schema, unless the routes omit agency_id
        if single_agency:
            agencies.update(agency_ids)

        return agencies, routes


def _columns(database: sqlite3.Connection, table: str) -> list[str]:
    return [row[0] for row in database.execute("SELECT name FROM pragma_table_info(?)", (table,))]


def _selected(existing: list[str], columns: Sequence[str]) -> str:
    """SQL expressions of the columns as texts, missing values and columns being empty."""
    return ", ".join(
        f"COALESCE(CAST({quote_identifier(column)} AS TEXT), '')" if column in existing else "''"
        for column in columns
    )


def _rows(database: sqlite3.Connection, entity: str, columns: Sequence[str]) -> Iterator[tuple[str, ...]]:
    table = "gtfs_" + entity
    existing = _columns(database, table)
    if existing:
        yield from database.execute(f"SELECT {_selected(existing, columns)} FROM {quote_identifier(table)}")


def _is_key(column: Column) -> bool:
    """Whether a row is only retained if its ID is, which applies to shared and to selectable records."""
    return column.relation is Relation.IDENTIFIES_SHARED or (
        column.relation is Relation.IDENTIFIES and column.target in ENTITY_IDS.values()
    )


def _read_columns(columns: Mapping[str, Column]) -> list[str]:
    """Names of the columns needed to decide whether a row is retained."""
    names = dict.fromkeys(columns)
    for column in columns.values():
        if column.part_if:
            names[column.part_if[0]] = None
        
        if column.relation is Relation.BELONGS_TO_RECORD:
            names[column.target] = None

    return list(names)


def _row_check(
    columns: Mapping[str, Column], names: list[str], retained_ids: Ids, used_ids: Ids
) -> Callable[..., bool]:
    """Translate the schema of an entity into a check whether a row with the values of names is retained.

    The check is prepared once, as it is called for every row. It sees IDs which are retained later on.
    """
    position = {name: index for index, name in enumerate(names)}
    required, records, keys, parts = [], [], [], []
    for name, column in columns.items():
        if column.relation is Relation.BELONGS_TO:
            required.append((position[name], retained_ids[column.target]))
        elif column.relation is Relation.BELONGS_TO_RECORD:
            records.append((position[name], position[column.target]))
        elif _is_key(column):
            keys.append((position[name], retained_ids[column.target],
                         used_ids[column.target] if column.general_if_unused else None))
        
        if column.part_if:
            parts.append((position[name], retained_ids[column.target], position[column.part_if[0]], column.part_if[1]))

    record_ids = {
        name: retained_ids[entity.record_id[0]] for name, entity in SCHEMA.items() if len(entity.record_id) == 1
    }

    def is_retained(*values: str) -> bool:
        for index, ids in required:
            if values[index] and values[index] not in ids:
                return False
        
        for index, entity_index in records:
            ids = record_ids.get(values[entity_index])
            if ids is not None and values[index] not in ids:
                return False

        if not keys:
            return True
        
        for index, ids, used in keys:
            if values[index] in ids or (used is not None and values[index] not in used):
                return True

        return any(values[other] in allowed and values[index] in ids for index, ids, other, allowed in parts)

    return is_retained


def _used_ids(database: sqlite3.Connection) -> Ids:
    """IDs referred to by any row of the original feed, as far as needed for records which are general if unused."""
    targets = {
        column.target for entity in SCHEMA.values() for column in entity.columns.values() if column.general_if_unused
    }

    used_ids: Ids = defaultdict(set)
    for target in targets:
        for entity, name in find_columns(target, Relation.REFERS_TO, Relation.DESCRIBES):
            used_ids[target].update(row[0] for row in _rows(database, entity, [name]))

    return used_ids


def _dependencies(columns: Mapping[str, Column]) -> list[str]:
    """Names of the IDs which decide whether rows of an entity are retained."""
    names = {
        column.target for column in columns.values()
        if column.relation is Relation.BELONGS_TO or _is_key(column) or column.part_if
    }
    
    if any(column.relation is Relation.BELONGS_TO_RECORD for column in columns.values()):
        names.update(entity.record_id[0] for entity in SCHEMA.values() if len(entity.record_id) == 1)

    return sorted(names)


def _related_ids(database: sqlite3.Connection, seeds: Mapping[str, set[str]], used_ids: Ids) -> Ids:
    """Follow the schema from the seeds until the IDs of everything related to them are found."""
    retained_ids: Ids = defaultdict(set, {name: set(ids) for name, ids in seeds.items()})

    scanned: dict[str, list[int]] = {}
    changed = True
    while changed:
        changed = False
        for entity, definition in SCHEMA.items():
            columns = definition.columns
            # entities only being referred to do not contribute any IDs and need not to be scanned here
            if not any(
                column.relation in CONTRIBUTING_RELATIONS or column.general_if_unused for column in columns.values()
            ):
                continue

            # scan an entity again only if the IDs it depends on have changed, IDs are only ever added
            state = [len(retained_ids[name]) for name in _dependencies(columns)]
            if scanned.get(entity) == state:
                continue

            scanned[entity] = state
            changed = True

            names = _read_columns(columns)
            is_retained = _row_check(columns, names, retained_ids, used_ids)
            contributions = [
                (
                    names.index(name),
                    retained_ids[column.target],
                    # added for an empty value
                    _recorded_ids(database, {column.target})[column.target] if column.empty_refers_to_all else set(),
                )
                for name, column in columns.items()
                if column.relation in CONTRIBUTING_RELATIONS or _is_key(column)
            ]
            
            for row in _rows(database, entity, names):
                if is_retained(*row):
                    for index, ids, ids_if_empty in contributions:
                        if row[index]:
                            ids.add(row[index])
                        else:
                            ids.update(ids_if_empty)

    return retained_ids


def _recorded_ids(database: sqlite3.Connection, targets: set[str]) -> Ids:
    """IDs of the records which the feed currently identifies or refers to."""
    recorded_ids: Ids = defaultdict(set)
    for target in targets:
        for entity, name in find_columns(
            target, Relation.IDENTIFIES, Relation.IDENTIFIES_SHARED, Relation.REFERS_TO, Relation.DESCRIBES
        ):
            recorded_ids[target].update(row[0] for row in _rows(database, entity, [name]) if row[0])

    return recorded_ids


def _remove_unrelated(database: sqlite3.Connection, retained_ids: Ids, used_ids: Ids) -> None:
    entities = [
        name.removeprefix("gtfs_") for name, in database.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB 'gtfs_*' ORDER BY name"
        )
    ]
    previous_counts = {entity: _count(database, entity) for entity in entities}

    custom_entities = [entity for entity in entities if entity not in SCHEMA]
    names_of_references = reference_names()
    custom_targets = {
        names_of_references[column]
        for entity in custom_entities
        for column in _columns(database, "gtfs_" + entity) if column in names_of_references
    }
    
    previous_ids = _recorded_ids(database, custom_targets)

    for entity in entities:
        table = "gtfs_" + entity
        if entity in SCHEMA and SCHEMA[entity].columns:
            columns = SCHEMA[entity].columns
            names = _read_columns(columns)
            database.create_function("is_retained", len(names), _row_check(columns, names, retained_ids, used_ids))
            database.execute(
                f"DELETE FROM {quote_identifier(table)} "
                f"WHERE NOT is_retained({_selected(_columns(database, table), names)})"
            )

    # these depend on the records which are left after removing everything else
    _remove_orphaned_details(database)
    remaining_ids = _recorded_ids(database, custom_targets)
    removed_ids = {target: previous_ids[target] - remaining_ids[target] for target in custom_targets}
    _remove_custom_references(database, custom_entities, removed_ids)
    _remove_orphaned_translations(database)

    for entity in entities:
        count = _count(database, entity)
        if count < previous_counts[entity]:
            LOGGER.debug("removed %d rows from entity %s", previous_counts[entity] - count, entity)
        
        required = entity in SCHEMA and SCHEMA[entity].required
        if not count and previous_counts[entity] and not required:
            LOGGER.debug("removing empty entity %s", entity)
            database.execute(f"DROP TABLE {quote_identifier('gtfs_' + entity)}")


def _remove_custom_references(
    database: sqlite3.Connection, entities: list[str], removed_ids: Mapping[str, set[str]]
) -> None:
    """Remove rows of entities unknown to the schema referring to a removed record by a column named like its ID.

    Other values are kept, as such a column does not necessarily refer to a record of GTFS.
    """
    names_of_references = reference_names()
    database.create_function("is_removed", 2, lambda target, value: value in removed_ids[target])
    for entity in entities:
        table = "gtfs_" + entity
        references = [column for column in _columns(database, table) if column in names_of_references]
        if references:
            condition = " OR ".join(f"is_removed(?, CAST({quote_identifier(column)} AS TEXT))" for column in references)
            database.execute(
                f"DELETE FROM {quote_identifier(table)} WHERE {condition}",
                [names_of_references[column] for column in references],
            )


def _count(database: sqlite3.Connection, entity: str) -> int:
    return database.execute(f"SELECT COUNT(*) FROM {quote_identifier('gtfs_' + entity)}").fetchone()[0]


def _remove_orphaned_details(database: sqlite3.Connection) -> None:
    """Remove the rows describing a record which was not retained after all."""
    for entity, definition in SCHEMA.items():
        table = "gtfs_" + entity
        for name, column in definition.columns.items():
            if column.relation is not Relation.DESCRIBES or name not in _columns(database, table):
                continue

            records = " UNION ".join(
                f"SELECT {quote_identifier(id_name)} FROM {quote_identifier('gtfs_' + id_entity)} "
                f"WHERE {quote_identifier(id_name)} IS NOT NULL"
                for id_entity, id_name in find_columns(
                    column.target, Relation.IDENTIFIES, Relation.IDENTIFIES_SHARED
                )
                if id_name in _columns(database, "gtfs_" + id_entity)
            )
            
            orphaned = f"{quote_identifier(name)} NOT IN ({records})" if records else "1"
            database.execute(
                f"DELETE FROM {quote_identifier(table)} WHERE {quote_identifier(name)} != '' AND {orphaned}"
            )


def _existing_records(database: sqlite3.Connection, entity: str) -> str | None:
    """Query of the IDs of all records of the entity, None if the entity cannot have any."""
    columns = _columns(database, "gtfs_" + entity)
    record_id = SCHEMA[entity].record_id
    if not all(column in columns for column in record_id):
        return None

    selected = ", ".join(quote_identifier(column) for column in record_id)

    return f"SELECT {selected} FROM {quote_identifier('gtfs_' + entity)}"


def _remove_orphaned_translations(database: sqlite3.Connection) -> None:
    """Remove translations of removed records, referenced either by their ID or by the translated value."""
    columns = _columns(database, "gtfs_translations")
    if "table_name" not in columns:
        return

    for entity, definition in SCHEMA.items():
        if not definition.record_id:
            continue

        if "record_id" in columns:
            records = _existing_records(database, entity)
            referenced = "record_id"
            if len(definition.record_id) > 1:
                referenced = "(record_id, record_sub_id)"
                records = records if "record_sub_id" in columns else None

            orphaned = f"{referenced} NOT IN ({records})" if records else "1"
            database.execute(
                f"DELETE FROM gtfs_translations WHERE table_name = ? AND record_id != '' AND {orphaned}", (entity,)
            )

        if {"field_name", "field_value"} <= set(columns):
            table = "gtfs_" + entity
            for field in _columns(database, table):
                database.execute(
                    "DELETE FROM gtfs_translations WHERE table_name = ? AND field_name = ? AND field_value != '' "
                    f"AND field_value NOT IN (SELECT {quote_identifier(field)} FROM {quote_identifier(table)} "
                    f"WHERE {quote_identifier(field)} IS NOT NULL)",
                    (entity, field),
                )
