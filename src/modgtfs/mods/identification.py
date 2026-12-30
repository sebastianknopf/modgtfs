"""Identification of records of an additional feed with existing records of a feed."""
import math
import sqlite3
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import groupby
from operator import itemgetter

import pygeohash
from rapidfuzz import process
from rapidfuzz.distance import Levenshtein

from modgtfs.mods.base_action import entity_rows

# names match if their similarity based on the Levenshtein distance exceeds this percentage
NAME_SIMILARITY = 95
# criteria comparing names by their similarity, position by distance, all other criteria compare for equality
NAME_CRITERIA = frozenset({"name", "short_name", "long_name"})
# positions match if they are closer than this distance in meters
MAXIMUM_DISTANCE = 50
# geohash cells of this precision are larger than the maximum distance up to a latitude of 70 degrees,
# so that a close position is always within the same or a neighboring cell
GEOHASH_PRECISION = 7
METERS_PER_DEGREE = 111_320
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# days of services are counted from here, to hold them as bits of a number
FIRST_DAY = date(1970, 1, 1)


@dataclass(frozen=True)
class Identifiable:
    """An entity of the identification parameter."""

    entity: str
    id_column: str
    # available criteria with the column each of them compares
    criteria: Mapping[str, str]


# in the order of identification, as trips are compared by their stops and routes
IDENTIFIABLE = {
    "agencies": Identifiable("agency", "agency_id", {"id": "agency_id"}),
    
    # position is not a column of stops, it is made of stop_lat and stop_lon
    "stops": Identifiable("stops", "stop_id", {"id": "stop_id", "name": "stop_name", "position": "position"}),
    "routes": Identifiable("routes", "route_id", {
        "id": "route_id",
        "short_name": "route_short_name",
        "long_name": "route_long_name",
        "type": "route_type",
    }),
    
    # start_time and start_stop_id are not columns of trips, they are taken from the first stop time
    "trips": Identifiable("trips", "trip_id", {
        "id": "trip_id",
        "start_time": "start_time",
        "start_stop_id": "start_stop_id",
        "route_id": "route_id",
    }),
}


@dataclass(frozen=True)
class Record:
    """The values of a record which are compared according to the criteria."""

    id: str
    # values which need to be equal, None if the record cannot be identified as one of them is missing
    exact: tuple[str, ...] | None
    # normalized names which need to be similar
    names: tuple[str, ...]
    # effective service days of a trip as bits, a record is only identified with one covering all of them
    days: int = 0
    # latitude and longitude, only given if records are identified by their position
    position: tuple[float, float] | None = None


def service_days(database: sqlite3.Connection) -> Iterator[tuple[str, int | None]]:
    """Services with the days they are effectively active on as bits, None if their dates are invalid."""
    weeks = {
        service: week for service, *week in entity_rows(
            database, "calendar", ["service_id", *WEEKDAYS, "start_date", "end_date"]
        )
    }

    exceptions = entity_rows(
        database, "calendar_dates", ["service_id", "date", "exception_type"], order_by='"service_id"'
    )
    
    for service, rows in groupby(exceptions, key=itemgetter(0)):
        yield service, _days(weeks.pop(service, None), rows)

    for service, week in weeks.items():
        yield service, _days(week, ())


def read_records(
    database: sqlite3.Connection, identifiable: Identifiable, criteria: Sequence[str],
    renamed: Mapping[str, Mapping[str, str]],
) -> Iterator[Record]:
    """Records of the entity, referring to stops and routes by the IDs given in renamed."""
    columns = [identifiable.criteria[criterion] for criterion in criteria]
    # a station must never be identified with a platform or an entrance of the same name,
    # trips are compared by the days of their service, so that no day gets lost
    is_trip = identifiable.entity == "trips"
    extra_columns = (["location_type", "stop_lat", "stop_lon"] if identifiable.entity == "stops"
                     else ["service_id"] if is_trip else [])
    days_of_services = dict(service_days(database)) if is_trip else {}
    starts = _trip_starts(database) if {"start_time", "start_stop_id"} & set(criteria) else {}

    for record_id, *row in entity_rows(
        database, identifiable.entity, [identifiable.id_column, *columns, *extra_columns]
    ):
        values = dict(zip(criteria, row))
        start_time, start_stop = starts.get(record_id, ("", ""))
        if "start_time" in values:
            values["start_time"] = _normalize_time(start_time)
        
        if "start_stop_id" in values:
            values["start_stop_id"] = renamed.get("stop_id", {}).get(start_stop, start_stop)
        
        if "route_id" in values and identifiable.entity == "trips":
            values["route_id"] = renamed.get("route_id", {}).get(values["route_id"], values["route_id"])

        compared_by_value = [c for c in criteria if c not in NAME_CRITERIA and c != "position"]
        exact = [values[criterion].strip() for criterion in compared_by_value]
        kind, position, days = "", None, 0
        if identifiable.entity == "stops":
            location_type, latitude, longitude = row[len(columns):]
            kind = location_type or "0"
            position = _position(latitude, longitude) if "position" in criteria else None
        elif is_trip:
            days = days_of_services.get(row[-1])

        identifiable_record = all(exact) and days is not None and (position is not None or "position" not in criteria)

        yield Record(
            record_id,
            (kind, *exact) if identifiable_record else None,
            tuple(_normalize_name(values[criterion]) for criterion in criteria if criterion in NAME_CRITERIA),
            days or 0,
            position,
        )


class Matcher:
    """Find the existing record matching a record in all criteria.

    Names of which both are empty count as equal, but never identify a record on their own. By position, the closest
    existing record matching the other criteria is taken.
    """

    def __init__(self, existing: Iterator[Record]) -> None:
        # IDs by the values which need to be equal and then by the names
        self.ids: dict[tuple[str, ...], dict[tuple[str, ...], list[str]]] = {}
        self.days: dict[str, int] = {}
        
        # records with a position by their geohash, to only compare records being close to each other
        self.cells: defaultdict[str, list[Record]] = defaultdict(list)
        for record in existing:
            if record.exact is not None and record.id:
                self.ids.setdefault(record.exact, {}).setdefault(record.names, []).append(record.id)
                self.days[record.id] = record.days
                
                if record.position is not None:
                    self.cells[_geohash(record.position)].append(record)

        self.names = {exact: list(by_names) for exact, by_names in self.ids.items()}
        self._choices: dict[tuple[tuple[str, ...], int], list[str]] = {}

    def match(self, record: Record) -> str | None:
        """ID of the best matching existing record, preferring the same ID, None if there is no match."""
        by_names = self.ids.get(record.exact) if record.exact is not None else None
        if not by_names:
            return None

        if record.position is not None:
            return self._match_by_position(record)

        best_score, best_ids = 0.0, []
        for names in self._candidates(record):
            # the existing record needs to be active on all days of the record
            covering = [existing for existing in by_names[names] if not record.days & ~self.days[existing]]
            score = _score(record.names, names)
            if not covering or score is None or score < best_score:
                continue
            
            if score > best_score:
                best_score, best_ids = score, []

            best_ids.extend(covering)

        if not best_ids:
            return None

        return record.id if record.id in best_ids else best_ids[0]

    def _match_by_position(self, record: Record) -> str | None:
        """ID of the closest existing record near the record and matching all other criteria, None if there is none.

        Of several equally close records, the one with the same ID is preferred.
        """
        candidates = [
            (distance, other.id != record.id, other.id)
            for cell in pygeohash.get_neighbors(_geohash(record.position), include_self=True)
            for other in self.cells.get(cell, [])
            if (distance := _distance(record.position, other.position)) < MAXIMUM_DISTANCE
            and other.exact == record.exact
            and not record.days & ~other.days
            and _score(record.names, other.names) is not None
        ]

        return min(candidates)[2] if candidates else None

    def _candidates(self, record: Record) -> list[tuple[str, ...]]:
        """Names of existing records which are worth being compared with those of the record."""
        position = next((index for index, name in enumerate(record.names) if name), None)
        if position is None:
            # without any name, only equal values can identify the record, the first of them being its kind
            usable = not record.names or len(record.exact) > 1
            return [record.names] if usable and record.names in self.ids[record.exact] else []

        key = (record.exact, position)
        if key not in self._choices:
            self._choices[key] = [names[position] for names in self.names[record.exact]]

        similar = process.extract(
            record.names[position], self._choices[key], scorer=Levenshtein.normalized_similarity,
            score_cutoff=NAME_SIMILARITY / 100, limit=None,
        )

        return [self.names[record.exact][index] for _, _, index in similar]


def _score(names: tuple[str, ...], others: tuple[str, ...]) -> float | None:
    """Lowest similarity of the names, None if any of them is not similar enough."""
    score = 1.0
    for name, other in zip(names, others):
        if name or other:
            longest = max(len(name), len(other))
            distance = Levenshtein.distance(name, other)
            if (longest - distance) * 100 <= NAME_SIMILARITY * longest:
                return None

            score = min(score, 1 - distance / longest)

    return score


def _position(latitude: str, longitude: str) -> tuple[float, float] | None:
    try:
        position = float(latitude), float(longitude)
    except ValueError:
        return None

    return position if -90 <= position[0] <= 90 and -180 <= position[1] <= 180 else None


def _geohash(position: tuple[float, float]) -> str:
    return pygeohash.encode(*position, precision=GEOHASH_PRECISION)


def _distance(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Distance in meters on a plane, which is accurate enough for positions close to each other."""
    north = (first[0] - second[0]) * METERS_PER_DEGREE
    east = (first[1] - second[1]) * METERS_PER_DEGREE * math.cos(math.radians((first[0] + second[0]) / 2))

    return math.hypot(north, east)


def _date(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def _days(week: list[str] | None, exceptions: Iterable[tuple[str, ...]]) -> int | None:
    """Days of a service as bits, None if its dates are invalid."""
    days = 0
    try:
        if week:
            *weekdays, start, end = week
            day, last = _date(start), _date(end)
            while day <= last:
                if weekdays[day.weekday()] == "1":
                    days |= 1 << (day - FIRST_DAY).days
                day += timedelta(days=1)

        for _, exception_date, exception_type in exceptions:
            if exception_type == "1":
                days |= 1 << (_date(exception_date) - FIRST_DAY).days
            elif exception_type == "2":
                days &= ~(1 << (_date(exception_date) - FIRST_DAY).days)
    
    except ValueError:
        return None

    return days


def _normalize_name(name: str) -> str:
    """Ignore differences in case, spacing and unicode representation."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _normalize_time(time: str) -> str:
    parts = time.strip().split(":")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        return ":".join(part.zfill(2) for part in parts)

    return time.strip()


def _trip_starts(database: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """Departure time and stop of the first stop time of each trip."""
    stop_times = entity_rows(
        database, "stop_times", ["trip_id", "departure_time", "arrival_time", "stop_id"],
        order_by='"trip_id", CAST("stop_sequence" AS INTEGER)',
    )

    starts = {}
    for trip, rows in groupby(stop_times, key=itemgetter(0)):
        _, departure, arrival, stop = next(rows)
        starts[trip] = (departure or arrival, stop)

    return starts
