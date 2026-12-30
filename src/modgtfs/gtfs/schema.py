"""Generic pseudo schema of GTFS and its extensions, describing how the records of the entities are related.

Entities are named like their files without extension, IDs like the column usually holding them, e.g. stop_id.
Only columns identifying records or relating them to each other are listed. To support a new file or column,
add it to SCHEMA. Each listed column has one of these relations:

    identifies(id)             ID of an independent record, others can refer to it
    identifies_shared(id)      ID of a shared record which only exists to be referred to, e.g. a stop or a shape
    belongs_to(id)             the row is part of the referenced record, an empty value refers to all records
    refers_to(id)              the row needs the referenced record
    describes(id)              the row needs the referenced record and is part of it
    belongs_to_record(column)  like belongs_to, for a record of the entity named in the given column
"""
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto


class Relation(Enum):
    IDENTIFIES = auto()
    IDENTIFIES_SHARED = auto()
    BELONGS_TO = auto()
    REFERS_TO = auto()
    DESCRIBES = auto()
    BELONGS_TO_RECORD = auto()


@dataclass(frozen=True)
class Column:
    relation: Relation
    # name of the ID, or of the column naming the entity for BELONGS_TO_RECORD
    target: str
    # the row is also part of the referenced record, if the given column has one of the given values
    part_if: tuple[str, tuple[str, ...]] | None = None
    # a shared record which applies to the whole feed if nothing refers to it
    general_if_unused: bool = False
    # an empty value means that the row needs all records instead of none
    empty_refers_to_all: bool = False
    # the rows make up the referenced record and are only taken over together with it
    composes: bool = False


@dataclass(frozen=True)
class Entity:
    columns: Mapping[str, Column] = field(default_factory=dict)
    # columns by which translations and notice assignments identify a record
    record_id: tuple[str, ...] = ()
    # whether every feed needs this entity
    required: bool = False
    # columns being unique together, only needed for entities relating records to each other
    primary_key: tuple[str, ...] = ()
    # whether the entity has a single row only
    singleton: bool = False


def identifies(target: str) -> Column:
    return Column(Relation.IDENTIFIES, target)


def identifies_shared(target: str, general_if_unused: bool = False) -> Column:
    return Column(Relation.IDENTIFIES_SHARED, target, general_if_unused=general_if_unused)


def belongs_to(target: str, composes: bool = False) -> Column:
    return Column(Relation.BELONGS_TO, target, composes=composes)


def refers_to(
    target: str, part_if: tuple[str, tuple[str, ...]] | None = None, empty_refers_to_all: bool = False
) -> Column:
    return Column(Relation.REFERS_TO, target, part_if=part_if, empty_refers_to_all=empty_refers_to_all)


def describes(target: str) -> Column:
    return Column(Relation.DESCRIBES, target)


def belongs_to_record(column: str) -> Column:
    return Column(Relation.BELONGS_TO_RECORD, column)


SCHEMA: Mapping[str, Entity] = {
    # network
    "agency": Entity({
        "agency_id": identifies_shared("agency_id"),
        "ticketing_deep_link_id": refers_to("ticketing_deep_link_id"),
    }, record_id=("agency_id",), required=True),
    "routes": Entity({
        "route_id": identifies("route_id"),
        "agency_id": refers_to("agency_id"),
        "network_id": refers_to("network_id"),
        "ticketing_deep_link_id": refers_to("ticketing_deep_link_id"),
    }, record_id=("route_id",), required=True),
    "networks": Entity({"network_id": identifies_shared("network_id")}),
    "route_networks": Entity(
        {"route_id": belongs_to("route_id"), "network_id": refers_to("network_id")}, primary_key=("route_id",)
    ),
    # timetable
    "trips": Entity({
        "trip_id": identifies("trip_id"),
        "route_id": belongs_to("route_id"),
        "service_id": refers_to("service_id"),
        "shape_id": refers_to("shape_id"),
    }, record_id=("trip_id",), required=True),
    "stop_times": Entity({
        "trip_id": belongs_to("trip_id", composes=True),
        "stop_id": refers_to("stop_id"),
        "location_group_id": refers_to("location_group_id"),
        "location_id": refers_to("location_id"),
        "pickup_booking_rule_id": refers_to("booking_rule_id"),
        "drop_off_booking_rule_id": refers_to("booking_rule_id"),
    }, record_id=("trip_id", "stop_sequence"), required=True),
    "frequencies": Entity({"trip_id": belongs_to("trip_id", composes=True)}),
    # flexible services
    "location_groups": Entity({"location_group_id": identifies_shared("location_group_id")}),
    "location_group_stops": Entity({
        "location_group_id": belongs_to("location_group_id"),
        "stop_id": refers_to("stop_id"),
    }),
    "locations": Entity({"id": identifies_shared("location_id")}),
    "booking_rules": Entity({
        "booking_rule_id": identifies_shared("booking_rule_id"),
        "prior_notice_service_id": refers_to("service_id"),
    }),
    # stops and stations, entrances, generic nodes and boarding areas are part of their parent
    "stops": Entity({
        "stop_id": identifies_shared("stop_id"),
        "parent_station": refers_to("stop_id", part_if=("location_type", ("2", "3", "4"))),
        "level_id": refers_to("level_id"),
        "zone_id": refers_to("zone_id"),
    }, record_id=("stop_id",), required=True),
    "levels": Entity({"level_id": identifies_shared("level_id")}, record_id=("level_id",)),
    "pathways": Entity({
        "pathway_id": identifies("pathway_id"),
        "from_stop_id": belongs_to("stop_id"),
        "to_stop_id": belongs_to("stop_id"),
    }, record_id=("pathway_id",)),
    "transfers": Entity({
        "from_stop_id": belongs_to("stop_id"),
        "to_stop_id": belongs_to("stop_id"),
        "from_route_id": belongs_to("route_id"),
        "to_route_id": belongs_to("route_id"),
        "from_trip_id": belongs_to("trip_id"),
        "to_trip_id": belongs_to("trip_id"),
    }, primary_key=("from_stop_id", "to_stop_id", "from_route_id", "to_route_id", "from_trip_id", "to_trip_id")),
    # fares
    "fare_rules": Entity({
        "fare_id": describes("fare_id"),
        "route_id": belongs_to("route_id"),
        "origin_id": belongs_to("zone_id"),
        "destination_id": belongs_to("zone_id"),
        "contains_id": belongs_to("zone_id"),
    }),
    # a fare without any rule applies to the whole feed
    "fare_attributes": Entity({
        "fare_id": identifies_shared("fare_id", general_if_unused=True),
        "agency_id": belongs_to("agency_id"),
    }),
    "stop_areas": Entity({"stop_id": belongs_to("stop_id"), "area_id": refers_to("area_id")}),
    "areas": Entity({"area_id": identifies_shared("area_id")}),
    "fare_leg_rules": Entity({
        "leg_group_id": identifies("leg_group_id"),
        "network_id": belongs_to("network_id"),
        "from_area_id": belongs_to("area_id"),
        "to_area_id": belongs_to("area_id"),
        "from_timeframe_group_id": refers_to("timeframe_group_id"),
        "to_timeframe_group_id": refers_to("timeframe_group_id"),
        "fare_product_id": refers_to("fare_product_id"),
    }, primary_key=(
        "network_id", "from_area_id", "to_area_id", "from_timeframe_group_id", "to_timeframe_group_id",
        "fare_product_id",
    )),
    "fare_leg_join_rules": Entity({
        "from_network_id": belongs_to("network_id"),
        "to_network_id": belongs_to("network_id"),
        "from_stop_id": belongs_to("stop_id"),
        "to_stop_id": belongs_to("stop_id"),
    }, primary_key=("from_network_id", "to_network_id", "from_stop_id", "to_stop_id")),
    "fare_transfer_rules": Entity({
        "from_leg_group_id": belongs_to("leg_group_id"),
        "to_leg_group_id": belongs_to("leg_group_id"),
        "fare_product_id": refers_to("fare_product_id"),
    }, primary_key=(
        "from_leg_group_id", "to_leg_group_id", "fare_product_id", "transfer_count", "duration_limit",
    )),
    "timeframes": Entity({
        "timeframe_group_id": identifies_shared("timeframe_group_id"),
        "service_id": refers_to("service_id"),
    }),
    "fare_products": Entity({
        "fare_product_id": identifies_shared("fare_product_id"),
        # a product without a rider category is available to all of them
        "rider_category_id": refers_to("rider_category_id", empty_refers_to_all=True),
        "fare_media_id": refers_to("fare_media_id"),
    }),
    "rider_categories": Entity({"rider_category_id": identifies_shared("rider_category_id")}),
    "fare_media": Entity({"fare_media_id": identifies_shared("fare_media_id")}),
    # service days and geometry
    "calendar": Entity({"service_id": identifies_shared("service_id")}),
    "calendar_dates": Entity({"service_id": identifies_shared("service_id")}),
    "shapes": Entity({"shape_id": identifies_shared("shape_id")}),
    # ticketing extension, deep links are referred to by agency and routes
    "ticketing_deep_links": Entity({"ticketing_deep_link_id": identifies_shared("ticketing_deep_link_id")}),
    "ticketing_identifiers": Entity(
        {"stop_id": belongs_to("stop_id"), "agency_id": belongs_to("agency_id")}, primary_key=("stop_id", "agency_id")
    ),
    # notices extension (draft)
    "trip_segments": Entity({
        "trip_segment_id": identifies("trip_segment_id"),
        "trip_id": belongs_to("trip_id"),
    }, record_id=("trip_segment_id",)),
    "notice_assignments": Entity({
        "record_id": belongs_to_record("table_name"),
        "notice_id": refers_to("notice_id"),
    }),
    "notices": Entity({"notice_id": identifies_shared("notice_id")}, record_id=("notice_id",)),
    # general information, translations refer to records by their record_id
    "attributions": Entity({
        "attribution_id": identifies("attribution_id"),
        "agency_id": belongs_to("agency_id"),
        "route_id": belongs_to("route_id"),
        "trip_id": belongs_to("trip_id"),
    }, record_id=("attribution_id",)),
    "translations": Entity(
        primary_key=("table_name", "field_name", "language", "record_id", "record_sub_id", "field_value")
    ),
    "feed_info": Entity(singleton=True),
}


def find_columns(target: str, *relations: Relation) -> Iterator[tuple[str, str]]:
    """Entities and their columns having one of the relations to the ID."""
    for entity_name, entity in SCHEMA.items():
        for name, column in entity.columns.items():
            if column.target == target and column.relation in relations:
                yield entity_name, name


def reference_names() -> dict[str, str]:
    """Column names by which entities unknown to the schema are assumed to refer to an ID."""
    return {
        name: column.target
        for entity in SCHEMA.values()
        for name, column in entity.columns.items()
        if column.relation is not Relation.BELONGS_TO_RECORD and name.endswith(column.target)
    }
