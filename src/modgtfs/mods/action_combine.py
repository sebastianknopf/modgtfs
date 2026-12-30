"""The COMBINE action of a mod."""
import hashlib
import json
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import groupby
from operator import itemgetter

from modgtfs.gtfs.importer import GtfsImporter
from modgtfs.gtfs.schema import SCHEMA, Entity, Relation, find_columns, reference_names
from modgtfs.mods.base_action import (
    ActionDefinition,
    BaseAction,
    entity_rows,
    quote_identifier,
    table_columns,
)

LOGGER = logging.getLogger(__name__)

# entities of the identification parameter with their ID
IDENTIFIABLE_ENTITIES = {"agencies": "agency_id", "stops": "stop_id", "routes": "route_id", "trips": "trip_id"}
# available ways to identify a record of the additional feed with one of the feed
IDENTIFICATION_CRITERIA = ("id",)

# relations of columns holding the ID of their record
IDENTIFYING = (Relation.IDENTIFIES, Relation.IDENTIFIES_SHARED)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class CombineAction(BaseAction):
    """Take all records of an additional GTFS feed into the feed.

    Records identified with an existing one are not taken over, references to them then refer to the existing one.
    The additional feed is streamed into a temporary database on disk, only changed IDs are held in memory.
    """

    def __init__(self, definition: ActionDefinition) -> None:
        super().__init__(definition)

        if definition.filename is None or not definition.filename.is_file():
            raise ValueError(f"file {definition.filename} not found")

        for entity, criteria in definition.identification.items():
            if entity not in IDENTIFIABLE_ENTITIES:
                raise ValueError(f"identification supports {', '.join(IDENTIFIABLE_ENTITIES)}, not {entity}")
            
            if any(criterion not in IDENTIFICATION_CRITERIA for criterion in criteria):
                raise ValueError(f"identification of {entity} supports {', '.join(IDENTIFICATION_CRITERIA)} only")

    def apply(self, database: sqlite3.Connection) -> None:
        # an empty path creates a temporary database which SQLite moves to disk as it grows
        with closing(sqlite3.connect("")) as additional:
            GtfsImporter().import_archive(self.definition.filename, additional)

            _name_single_agencies(database, additional)
            _collect_ids(database)

            merge = _Merge(database, additional, self.option("remap_colliding_ids"))
            identified = {IDENTIFIABLE_ENTITIES[entity] for entity in self.definition.identification}
            if self.option("combine_calendar_data"):
                merge.services()

            targets = sorted({column.target for entity in SCHEMA.values() for column in entity.columns.values()
                              if column.relation in IDENTIFYING})
            # shapes are resolved last, as re-using them depends on the stops and trips
            for target in targets:
                if target != "shape_id":
                    merge.ids(target, target in identified)
            
            if self.option("combine_shape_data"):
                merge.shapes()
            
            merge.ids("shape_id", False)

            for entity in _entities(additional):
                merge.insert(entity)

            database.execute("DROP TABLE temp.combine_ids")


class _Merge:
    """Merge an additional feed into the feed, keeping track of the IDs which change."""

    def __init__(self, database: sqlite3.Connection, additional: sqlite3.Connection, remap: bool) -> None:
        self.database = database
        self.additional = additional
        self.remap = remap
        
        # original IDs of records of the additional feed which are not taken over
        self.merged: defaultdict[str, set[str]] = defaultdict(set)
        # original IDs of the additional feed with the ID to use instead
        self.renamed: defaultdict[str, dict[str, str]] = defaultdict(dict)
        # trips of the additional feed with the existing shape to use instead of their own one
        self.trip_shapes: dict[str, str] = {}

    def services(self) -> None:
        """Use existing services for services of the additional feed being active on exactly the same days."""
        existing = dict(_service_signatures(self.database))
        by_signature: dict[bytes, str] = {}
        for service, signature in existing.items():
            if signature is not None:
                by_signature.setdefault(signature, service)

        for service, signature in _service_signatures(self.additional):
            if signature is None:
                continue

            match = service if existing.get(service) == signature else by_signature.get(signature)
            if match is not None:
                self.merged["service_id"].add(service)
                if match != service:
                    self.renamed["service_id"][service] = match

        LOGGER.debug("combined %d services with existing ones", len(self.merged["service_id"]))

    def ids(self, target: str, identified: bool) -> None:
        """Decide for each record of the additional feed with an existing ID whether it is merged or remapped."""
        columns = _present_columns(self.additional, target, *IDENTIFYING)
        if not columns:
            return

        query = " UNION ".join(
            f"SELECT CAST({quote_identifier(name)} AS TEXT) FROM {quote_identifier('gtfs_' + entity)} "
            f"WHERE {quote_identifier(name)} != ''"
            for entity, name in columns
        )

        merged, colliding = 0, set()
        for value, in self.additional.execute(query):
            if value in self.merged[target] or not self._exists(target, value):
                continue

            if identified:
                self.merged[target].add(value)
                merged += 1
            else:
                colliding.add(value)

        if merged:
            LOGGER.debug("merged %d records identified by %s", merged, target)
        if colliding:
            self._remap(target, colliding, columns)

    def shapes(self) -> None:
        """Use existing shapes for trips of the additional feed having exactly the same stop pattern."""
        patterns: defaultdict[bytes, list[str]] = defaultdict(list)
        for trip, pattern in _stop_patterns(self.additional, self.renamed):
            if trip not in self.merged["trip_id"]:
                patterns[pattern].append(trip)

        existing_shapes = {
            trip: shape for trip, shape in entity_rows(self.database, "trips", ["trip_id", "shape_id"]) if shape
        }
        
        if patterns and existing_shapes:
            for trip, pattern in _stop_patterns(self.database):
                if trip in existing_shapes and pattern in patterns:
                    for additional_trip in patterns.pop(pattern):
                        self.trip_shapes[additional_trip] = existing_shapes[trip]

        # shapes which are not needed anymore are not taken over
        replaced, needed = set(), set()
        for trip, shape in entity_rows(self.additional, "trips", ["trip_id", "shape_id"]):
            if trip in self.trip_shapes or trip in self.merged["trip_id"]:
                replaced.add(shape)
            else:
                needed.add(shape)
        
        self.merged["shape_id"] |= replaced - needed - {""}

        LOGGER.debug("re-using existing shapes for %d trips", len(self.trip_shapes))

    def insert(self, entity: str) -> None:
        """Stream the rows of an entity of the additional feed into the feed."""
        table = "gtfs_" + entity
        definition = SCHEMA.get(entity, Entity())

        if definition.singleton and table_columns(self.database, table):
            if self.database.execute(f"SELECT 1 FROM {quote_identifier(table)} LIMIT 1").fetchone():
                LOGGER.debug("keeping the existing entity %s", entity)
                return

        columns = table_columns(self.additional, table)
        selected = "*"
        if entity == "trips" and self.trip_shapes and "shape_id" not in columns:
            columns.append("shape_id")
            selected = "*, ''"

        if entity in SCHEMA:
            references = {name: column.target for name, column in definition.columns.items()
                          if column.relation is not Relation.BELONGS_TO_RECORD}
            own = [name for name, column in definition.columns.items()
                   if column.relation in IDENTIFYING or column.composes]
        else:
            references, own = reference_names(), []

        references = [(columns.index(name), target) for name, target in references.items() if name in columns]
        own = [(columns.index(name), definition.columns[name].target) for name in own if name in columns]

        _ensure_columns(self.database, table, columns)
        duplicate_check = _DuplicateCheck(self.database, self.additional, table, columns, definition, own)

        def rows() -> Iterator[list]:
            for row in self.additional.execute(f"SELECT {selected} FROM {quote_identifier(table)}"):
                values = list(row)
                if any(_text(values[index]) in self.merged[target] for index, target in own):
                    continue

                trip = _text(values[columns.index("trip_id")]) if entity == "trips" and "trip_id" in columns else ""
                for index, target in references:
                    values[index] = self.renamed[target].get(_text(values[index]), values[index])
                
                if "table_name" in columns and "record_id" in columns:
                    self._rename_record(values, columns)
                
                if trip in self.trip_shapes:
                    values[columns.index("shape_id")] = self.trip_shapes[trip]

                if not duplicate_check.is_duplicate(values):
                    yield values

        placeholders = ", ".join("?" for _ in columns)
        names = ", ".join(quote_identifier(name) for name in columns)
        cursor = self.database.executemany(
            f"INSERT INTO {quote_identifier(table)} ({names}) VALUES ({placeholders})", rows()
        )
        
        LOGGER.debug("added %d rows to entity %s", max(cursor.rowcount, 0), entity)
        duplicate_check.close()

    def _rename_record(self, values: list, columns: list[str]) -> None:
        """Rename the ID of a record referenced by the name of its entity, like in translations."""
        entity = SCHEMA.get(_text(values[columns.index("table_name")]))
        if entity and entity.record_id:
            index = columns.index("record_id")
            values[index] = self.renamed[entity.record_id[0]].get(_text(values[index]), values[index])

    def _exists(self, target: str, value: str) -> bool:
        return self.database.execute(
            "SELECT 1 FROM temp.combine_ids WHERE target = ? AND id = ?", (target, value)
        ).fetchone() is not None

    def _remap(self, target: str, colliding: set[str], columns: list[tuple[str, str]]) -> None:
        """Give colliding records a new ID made of their type and a digest of their rows."""
        if not self.remap:
            raise ValueError(
                f"{len(colliding)} IDs of {target} collide, e.g. {min(colliding)}, enable remap_colliding_ids"
            )

        digests = {value: hashlib.sha256() for value in colliding}
        for entity, name in columns:
            cursor = self.additional.execute(f"SELECT * FROM {quote_identifier('gtfs_' + entity)}")
            names = [description[0] for description in cursor.description]
            index = names.index(name)
            for row in cursor:
                digest = digests.get(_text(row[index]))
                if digest:
                    digest.update(_canonical(names, row))

        prefix = target.removesuffix("_id")
        assigned = set()
        for value, digest in digests.items():
            candidate = base = f"{prefix}-{digest.hexdigest()[:8]}"
            number = 2
            while candidate in assigned or self._exists(target, candidate):
                candidate = f"{base}-{number}"
                number += 1

            assigned.add(candidate)
            self.renamed[target][value] = candidate

        LOGGER.debug("remapped %d colliding IDs of %s", len(colliding), target)


class _DuplicateCheck:
    """Find rows relating records which the feed already relates.

    Rows having their own or a composing ID are new, as they would have been merged otherwise.
    """

    INDEX = "combine_duplicates"

    def __init__(
        self, database: sqlite3.Connection, additional: sqlite3.Connection, table: str, columns: list[str],
        definition: Entity, own: list[tuple[int, str]],
    ) -> None:
        self.database = database
        self.own = [index for index, _ in own]
        self.always = bool(definition.primary_key)

        existing = table_columns(database, table)
        key = [name for name in definition.primary_key or existing if name in existing]
        self.indexes = [columns.index(name) if name in columns else None for name in key]

        condition = " AND ".join(f"{_key_expression(name)} = ?" for name in key)
        self.query = f"SELECT 1 FROM {quote_identifier(table)} WHERE {condition} LIMIT 1"

        # an index keeps the check fast, but it is only created if there is a row to check
        anonymous = " AND ".join(f"{_key_expression(columns[index])} = ''" for index in self.own)
        self.active = bool(key) and database.execute(
            f"SELECT 1 FROM {quote_identifier(table)} LIMIT 1"
        ).fetchone() is not None and (self.always or additional.execute(
            f"SELECT 1 FROM {quote_identifier(table)}{' WHERE ' + anonymous if anonymous else ''} LIMIT 1"
        ).fetchone() is not None)
        
        if self.active:
            expressions = ", ".join(_key_expression(name) for name in key)
            database.execute(f"CREATE INDEX {self.INDEX} ON {quote_identifier(table)} ({expressions})")

    def is_duplicate(self, values: list) -> bool:
        if not self.active or (not self.always and any(_text(values[index]) for index in self.own)):
            return False

        parameters = [_text(values[index]) if index is not None else "" for index in self.indexes]

        return self.database.execute(self.query, parameters).fetchone() is not None

    def close(self) -> None:
        if self.active:
            self.database.execute(f"DROP INDEX {self.INDEX}")


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _key_expression(column: str) -> str:
    return f"COALESCE(CAST({quote_identifier(column)} AS TEXT), '')"


def _canonical(names: Sequence[str], row: Iterable) -> bytes:
    """Representation of a row which is independent of the order of its columns and of empty columns."""
    return json.dumps(sorted((name, _text(value)) for name, value in zip(names, row) if _text(value))).encode()


def _entities(database: sqlite3.Connection) -> list[str]:
    """Entities of the feed having at least one row."""
    tables = [name for name, in database.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB 'gtfs_*' ORDER BY name"
    )]

    return [table.removeprefix("gtfs_") for table in tables
            if database.execute(f"SELECT 1 FROM {quote_identifier(table)} LIMIT 1").fetchone()]


def _present_columns(database: sqlite3.Connection, target: str, *relations: Relation) -> list[tuple[str, str]]:
    return [(entity, name) for entity, name in find_columns(target, *relations)
            if name in table_columns(database, "gtfs_" + entity)]


def _ensure_columns(database: sqlite3.Connection, table: str, columns: Sequence[str]) -> None:
    """Create the table or add its missing columns."""
    existing = table_columns(database, table)
    if not existing:
        LOGGER.debug("creating entity %s", table.removeprefix("gtfs_"))
        definitions = ", ".join(f"{quote_identifier(name)} TEXT" for name in columns)
        database.execute(f"CREATE TABLE {quote_identifier(table)} ({definitions})")
        
        return

    # SQLite ignores the case of ASCII letters in column names
    present = {name.encode().lower() for name in existing}
    for name in columns:
        if name.encode().lower() not in present:
            LOGGER.debug("adding column %s to entity %s", name, table.removeprefix("gtfs_"))
            database.execute(f"ALTER TABLE {quote_identifier(table)} ADD COLUMN {quote_identifier(name)} TEXT")


def _name_single_agencies(database: sqlite3.Connection, additional: sqlite3.Connection) -> None:
    """Refer to agencies explicitly, which is required as soon as a feed has several of them.

    A feed with a single agency may omit agency_id, then an ID is derived from the agency.
    """
    feeds = (database, additional)
    if not all("agency" in _entities(feed) for feed in feeds):
        return

    for feed in feeds:
        cursor = feed.execute("SELECT * FROM gtfs_agency")
        names = [description[0] for description in cursor.description]
        agencies = cursor.fetchmany(2)
        if len(agencies) != 1:
            continue

        agency = dict(zip(names, agencies[0]))
        agency_id = _text(agency.get("agency_id")) or (
            f"agency-{hashlib.sha256(_canonical(names, agencies[0])).hexdigest()[:8]}"
        )
        
        for table in ("gtfs_agency", "gtfs_routes", "gtfs_fare_attributes"):
            if table_columns(feed, table):
                _ensure_columns(feed, table, ["agency_id"])
                feed.execute(f"UPDATE {table} SET agency_id = ? WHERE COALESCE(agency_id, '') = ''", (agency_id,))


def _collect_ids(database: sqlite3.Connection) -> None:
    """Collect the IDs of the records of the feed in a temporary table, to find collisions without using memory."""
    database.execute("DROP TABLE IF EXISTS temp.combine_ids")
    database.execute("CREATE TEMP TABLE combine_ids (target TEXT, id TEXT, PRIMARY KEY (target, id)) WITHOUT ROWID")

    targets = {column.target for entity in SCHEMA.values() for column in entity.columns.values()
               if column.relation in IDENTIFYING}
    for target in targets:
        # records like networks may only be referred to instead of being listed themselves
        columns = (_present_columns(database, target, *IDENTIFYING)
                   or _present_columns(database, target, Relation.REFERS_TO))
        for entity, name in columns:
            database.execute(
                f"INSERT OR IGNORE INTO temp.combine_ids SELECT ?, CAST({quote_identifier(name)} AS TEXT) "
                f"FROM {quote_identifier('gtfs_' + entity)} WHERE {quote_identifier(name)} != ''",
                (target,),
            )


def _service_signatures(database: sqlite3.Connection) -> Iterator[tuple[str, bytes | None]]:
    """Services with a digest of the days they are active on."""
    weeks = {
        service: week for service, *week in entity_rows(
            database, "calendar", ["service_id", *WEEKDAYS, "start_date", "end_date"]
        )
    }

    exceptions = entity_rows(
        database, "calendar_dates", ["service_id", "date", "exception_type"], order_by='"service_id"'
    )
    
    for service, rows in groupby(exceptions, key=itemgetter(0)):
        yield service, _signature(weeks.pop(service, None), rows)

    for service, week in weeks.items():
        yield service, _signature(week, ())


def _date(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def _signature(week: list[str] | None, exceptions: Iterable[tuple[str, ...]]) -> bytes | None:
    """Digest of the days of a service, None if its dates are invalid."""
    days = set()
    try:
        if week:
            *weekdays, start, end = week
            day, last = _date(start), _date(end)
            while day <= last:
                if weekdays[day.weekday()] == "1":
                    days.add(day)
                day += timedelta(days=1)

        for _, exception_date, exception_type in exceptions:
            if exception_type == "1":
                days.add(_date(exception_date))
            elif exception_type == "2":
                days.discard(_date(exception_date))
    except ValueError:
        return None

    return hashlib.sha256(",".join(day.isoformat() for day in sorted(days)).encode()).digest()


def _stop_patterns(
    database: sqlite3.Connection, renamed: dict[str, dict[str, str]] | None = None
) -> Iterator[tuple[str, bytes]]:
    """Trips with a digest of the stops and locations they serve in order, using the renamed IDs."""
    renamed = renamed or {}
    targets = ("stop_id", "location_group_id", "location_id")
    stop_times = entity_rows(
        database, "stop_times", ["trip_id", *targets], order_by='"trip_id", CAST("stop_sequence" AS INTEGER)'
    )
    
    for trip, rows in groupby(stop_times, key=itemgetter(0)):
        pattern = [
            [renamed.get(target, {}).get(value, value) for target, value in zip(targets, values)]
            for _, *values in rows
        ]
        
        yield trip, hashlib.sha256(json.dumps(pattern).encode()).digest()
