import logging
import sqlite3
from contextlib import closing

import pytest

from modgtfs.gtfs.schema import SCHEMA, Entity, belongs_to, identifies_shared, refers_to
from modgtfs.mods.action_retain import RetainAction
from modgtfs.mods.base_action import ActionDefinition
from modgtfs.mods.mod import Mod

# A1 runs R1 which serves platform P1 of station ST1, A2 runs R2 serving P2, A3 runs R3 serving P3
FEED = {
    "agency": ("agency_id agency_name", [("A1", "One"), ("A2", "Two"), ("A3", "Three")]),
    "routes": ("route_id agency_id network_id", [("R1", "A1", "N1"), ("R2", "A2", "N2"), ("R3", "A3", "")]),
    "trips": ("trip_id route_id service_id shape_id", [
        ("T1", "R1", "S1", "SH1"), ("T2", "R2", "S2", "SH2"), ("T3", "R3", "S3", ""),
    ]),
    "stop_times": ("trip_id stop_id stop_sequence", [("T1", "P1", "1"), ("T2", "P2", "1"), ("T3", "P3", "1")]),
    "stops": ("stop_id parent_station location_type level_id zone_id", [
        ("ST1", "", "1", "", ""), ("P1", "ST1", "0", "L1", "Z1"), ("P1B", "ST1", "0", "", ""),
        ("E1", "ST1", "2", "", ""), ("B1", "P1", "4", "", ""), ("P2", "", "", "L2", "Z2"),
        ("P3", "", "", "", ""), ("UNUSED", "", "", "", ""),
    ]),
    "levels": ("level_id", [("L1",), ("L2",)]),
    "calendar": ("service_id", [("S1",), ("S2",), ("S3",), ("S4",), ("UNUSED",)]),
    "calendar_dates": ("service_id", [("S2",)]),
    "shapes": ("shape_id", [("SH1",), ("SH2",)]),
    "transfers": ("from_stop_id to_stop_id", [("P1", "P1"), ("P1", "P2")]),
    "pathways": ("pathway_id from_stop_id to_stop_id", [("PW1", "E1", "P1"), ("PW2", "E1", "P1B")]),
    "fare_attributes": ("fare_id agency_id", [("F1", "A1"), ("F2", "A2"), ("F3", "")]),
    "fare_rules": ("fare_id route_id origin_id", [("F1", "R1", "Z1"), ("F2", "R2", ""), ("F3", "", "Z2")]),
    "areas": ("area_id", [("AR1",), ("AR2",)]),
    "stop_areas": ("area_id stop_id", [("AR1", "P1"), ("AR2", "P2")]),
    "networks": ("network_id", [("N1",), ("N2",)]),
    "fare_leg_rules": ("leg_group_id network_id from_area_id from_timeframe_group_id fare_product_id", [
        ("G1", "N1", "AR1", "TF1", "FP1"), ("G2", "N2", "", "TF2", "FP2"),
    ]),
    "fare_transfer_rules": ("from_leg_group_id to_leg_group_id", [("G1", "G1"), ("G1", "G2")]),
    "timeframes": ("timeframe_group_id service_id", [("TF1", "S4"), ("TF2", "S2")]),
    "fare_products": ("fare_product_id rider_category_id fare_media_id", [("FP1", "C1", "M1"), ("FP2", "C2", "M2")]),
    "rider_categories": ("rider_category_id", [("C1",), ("C2",)]),
    "fare_media": ("fare_media_id", [("M1",), ("M2",)]),
    "notices": ("notice_id", [("NO1",), ("NO2",)]),
    "notice_assignments": ("notice_id table_name record_id", [("NO1", "routes", "R1"), ("NO2", "trips", "T2")]),
    "translations": ("language table_name field_name record_id record_sub_id field_value", [
        ("a", "stops", "stop_name", "P1", "", ""), ("b", "stops", "stop_name", "P2", "", ""),
        ("c", "agency", "agency_name", "", "", "One"), ("d", "agency", "agency_name", "", "", "Two"),
        ("e", "stop_times", "stop_headsign", "T1", "1", ""), ("f", "stop_times", "stop_headsign", "T2", "1", ""),
        ("g", "feed_info", "feed_publisher_name", "", "", ""),
    ]),
    "attributions": ("attribution_id agency_id", [("AT1", ""), ("AT2", "A2")]),
    "feed_info": ("feed_publisher_name", [("Publisher",)]),
    "vehicles": ("vehicle_id", [("V1",)]),
}


def _database(feed):
    database = sqlite3.connect(":memory:")
    for entity, (columns, rows) in feed.items():
        names = columns.split()
        database.execute(f"CREATE TABLE gtfs_{entity} ({', '.join(f'{name} TEXT' for name in names)})")
        database.executemany(f"INSERT INTO gtfs_{entity} VALUES ({', '.join('?' for _ in names)})", rows)

    return database


@pytest.fixture
def database():
    with closing(_database(FEED)) as connection:
        yield connection


def _retain(entity, match, action_id="a", **options):
    return RetainAction(ActionDefinition(action_id, "RETAIN", entity, match=match, options=options))


def _first_columns(database):
    """Values of the first column of each entity."""
    tables = [name for name, in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {table[5:]: sorted(row[0] for row in database.execute(f"SELECT * FROM {table}")) for table in tables}


def test_retains_everything_related_to_an_agency(database):
    _retain("agency", {"agency_id": "A1"}).apply(database)

    assert _first_columns(database) == {
        "agency": ["A1"],
        "routes": ["R1"],
        "trips": ["T1"],
        "stop_times": ["T1"],
        "stops": ["B1", "E1", "P1", "ST1"],
        "levels": ["L1"],
        "calendar": ["S1", "S4"],
        "calendar_dates": [],
        "shapes": ["SH1"],
        "transfers": ["P1"],
        "pathways": ["PW1"],
        "fare_attributes": ["F1"],
        "fare_rules": ["F1"],
        "areas": ["AR1"],
        "stop_areas": ["AR1"],
        "networks": ["N1"],
        "fare_leg_rules": ["G1"],
        "fare_transfer_rules": ["G1"],
        "timeframes": ["TF1"],
        "fare_products": ["FP1"],
        "rider_categories": ["C1"],
        "fare_media": ["M1"],
        "notices": ["NO1"],
        "notice_assignments": ["NO1"],
        "translations": ["a", "c", "e", "g"],
        "attributions": ["AT1"],
        "feed_info": ["Publisher"],
        "vehicles": ["V1"],
    }


@pytest.mark.parametrize("options, removed", [
    ([{}, {}], set()),
    # one of the combined actions is enough
    ([{}, {"remove_entity_if_empty": True}], {"calendar_dates", "already_empty"}),
])
def test_removes_empty_entities_only_if_allowed(options, removed):
    # only the removed agency has trips
    feed = {
        "agency": ("agency_id", [("A1",), ("A2",)]),
        "routes": ("route_id agency_id", [("R1", "A1"), ("R2", "A2")]),
        "trips": ("trip_id route_id service_id", [("T2", "R2", "S2")]),
        "calendar_dates": ("service_id", [("S2",)]),
        "already_empty": ("value", []),
    }
    first, second = options
    action = _retain("agency", {"agency_id": "A1"}, **first)
    action.combine(_retain("agency", {"agency_id": "A1"}, "b", **second))

    with closing(_database(feed)) as database:
        action.apply(database)

        # trips is empty too, but every feed needs it
        assert set(feed) - set(_first_columns(database)) == removed


def test_retaining_routes_keeps_their_agencies(database):
    _retain("routes", {"route_id": "R2"}).apply(database)

    result = _first_columns(database)
    assert (result["agency"], result["routes"], result["stops"]) == (["A2"], ["R2"], ["P2"])
    assert result["calendar"] == ["S2"]
    assert result["calendar_dates"] == ["S2"]


def test_combines_all_retain_actions_of_a_mod(tmp_path, database, caplog):
    path = tmp_path / "retain.mod"
    path.write_text("""id: m
actions:
  - {id: first, action: RETAIN, entity: agency, match: {agency_id: A1}}
  - {id: between, action: REMOVE, entity: vehicles}
  - {id: second, action: RETAIN, entity: routes, match: {route_id: R3}}
""", encoding="utf-8")

    with caplog.at_level(logging.INFO):
        Mod.load(path).execute(database)

    result = _first_columns(database)
    assert result["agency"] == ["A1", "A3"]
    assert result["routes"] == ["R1", "R3"]
    assert result["stops"] == ["B1", "E1", "P1", "P3", "ST1"]
    assert [message for message in caplog.messages if message.startswith("applying")] == [
        "applying action first, second", "applying action between",
    ]


def test_retains_flexible_services_and_ticketing():
    feed = {
        "agency": ("agency_id ticketing_deep_link_id", [("A1", "DL1"), ("A2", "DL2")]),
        "routes": ("route_id agency_id", [("R1", "A1"), ("R2", "A2")]),
        "trips": ("trip_id route_id", [("T1", "R1"), ("T2", "R2")]),
        "stop_times": ("trip_id location_group_id location_id pickup_booking_rule_id", [
            ("T1", "LG1", "", "B1"), ("T2", "", "Z2", "B2"), ("T1", "", "Z1", ""),
        ]),
        "location_groups": ("location_group_id", [("LG1",), ("LG2",)]),
        "location_group_stops": ("location_group_id stop_id", [("LG1", "P1"), ("LG2", "P2")]),
        "stops": ("stop_id", [("P1",), ("P2",)]),
        "locations": ("id", [("Z1",), ("Z2",)]),
        "booking_rules": ("booking_rule_id prior_notice_service_id", [("B1", "S1"), ("B2", "S2")]),
        "calendar": ("service_id", [("S1",), ("S2",)]),
        "ticketing_deep_links": ("ticketing_deep_link_id", [("DL1",), ("DL2",)]),
        "ticketing_identifiers": ("ticketing_stop_id stop_id agency_id", [("X1", "P1", "A1"), ("X2", "P1", "A2")]),
    }
    with closing(_database(feed)) as database:
        _retain("agency", {"agency_id": "A1"}).apply(database)

        result = _first_columns(database)

    assert result["location_groups"] == ["LG1"]
    assert result["location_group_stops"] == ["LG1"]
    assert result["stops"] == ["P1"]
    assert result["locations"] == ["Z1"]
    assert result["booking_rules"] == ["B1"]
    assert result["calendar"] == ["S1"]
    assert result["ticketing_deep_links"] == ["DL1"]
    assert result["ticketing_identifiers"] == ["X1"]


def test_retains_the_deep_links_of_retained_routes_and_their_agencies():
    feed = {
        "agency": ("agency_id ticketing_deep_link_id", [("A1", "AGENCY1"), ("A2", "AGENCY2")]),
        "routes": ("route_id agency_id ticketing_deep_link_id", [("R1", "A1", "ROUTE1"), ("R2", "A2", "ROUTE2")]),
        "trips": ("trip_id route_id ticketing_trip_id", [("T1", "R1", "X"), ("T2", "R2", "Y")]),
        "stop_times": ("trip_id stop_id", [("T1", "P1"), ("T2", "P2")]),
        "stops": ("stop_id", [("P1",), ("P2",)]),
        "ticketing_deep_links": ("ticketing_deep_link_id", [
            ("AGENCY1",), ("AGENCY2",), ("ROUTE1",), ("ROUTE2",), ("UNUSED",),
        ]),
        "ticketing_identifiers": ("ticketing_stop_id stop_id agency_id", [
            ("KEPT", "P1", "A1"), ("OTHER_AGENCY", "P1", "A2"), ("OTHER_STOP", "P2", "A1"),
        ]),
    }
    with closing(_database(feed)) as database:
        _retain("routes", {"route_id": "R1"}).apply(database)

        result = _first_columns(database)
        trips = database.execute("SELECT ticketing_trip_id FROM gtfs_trips").fetchall()

    assert result["ticketing_deep_links"] == ["AGENCY1", "ROUTE1"]
    assert result["ticketing_identifiers"] == ["KEPT"]
    assert trips == [("X",)]


@pytest.mark.parametrize("categories_of_product, kept", [
    ("adult", ["adult"]),
    ("", ["adult", "child"]),
])
def test_product_without_rider_category_keeps_all_of_them(categories_of_product, kept):
    feed = {
        "agency": ("agency_id", [("A1",), ("A2",)]),
        "routes": ("route_id agency_id", [("R1", "A1"), ("R2", "A2")]),
        "fare_products": ("fare_product_id rider_category_id", [("FP1", categories_of_product)]),
        "fare_leg_rules": ("fare_product_id", [("FP1",)]),
        "rider_categories": ("rider_category_id", [("adult",), ("child",)]),
    }
    with closing(_database(feed)) as database:
        _retain("agency", {"agency_id": "A1"}).apply(database)

        assert _first_columns(database)["rider_categories"] == kept


def test_custom_entities_only_lose_rows_referring_to_removed_records(database):
    database.execute("CREATE TABLE gtfs_custom (name TEXT, route_id TEXT, area_id TEXT, zone_id TEXT)")
    database.executemany("INSERT INTO gtfs_custom VALUES (?, ?, ?, ?)", [
        ("retained route", "R1", "", ""),
        ("removed route", "R2", "", ""),
        ("removed zone", "", "", "Z2"),
        ("no reference", "", "", ""),
        ("unrelated values", "not a route", "my own area", "my own zone"),
    ])

    _retain("agency", {"agency_id": "A1"}).apply(database)

    assert _first_columns(database)["custom"] == ["no reference", "retained route", "unrelated values"]


def test_new_entities_only_need_a_schema_entry(database, monkeypatch):
    monkeypatch.setitem(SCHEMA, "vehicles", Entity({"vehicle_id": identifies_shared("vehicle_id")}))
    monkeypatch.setitem(
        SCHEMA, "duties", Entity({"journey": belongs_to("trip_id"), "vehicle": refers_to("vehicle_id")})
    )
    database.execute("INSERT INTO gtfs_vehicles VALUES ('V2')")
    database.execute("CREATE TABLE gtfs_duties (journey TEXT, vehicle TEXT)")
    database.executemany("INSERT INTO gtfs_duties VALUES (?, ?)", [("T1", "V1"), ("T2", "V2")])

    _retain("agency", {"agency_id": "A1"}).apply(database)

    result = _first_columns(database)
    assert (result["duties"], result["vehicles"]) == (["T1"], ["V1"])


def test_single_agency_may_omit_agency_id():
    feed = {
        "agency": ("agency_name", [("One",)]),
        "routes": ("route_id", [("R1",), ("R2",)]),
    }
    with closing(_database(feed)) as database:
        _retain("agency", {"agency_name": "One"}).apply(database)

        assert _first_columns(database) == {"agency": ["One"], "routes": ["R1", "R2"]}


def test_warns_about_actions_without_a_match(database, caplog):
    action = _retain("agency", {"agency_id": "A1"})
    action.combine(_retain("routes", {"route_id": "unknown"}, "b"))

    action.apply(database)

    assert "no matching rows retained from entity routes" in caplog.messages
    assert _first_columns(database)["routes"] == ["R1"]


@pytest.mark.parametrize("entity, match, message", [
    ("stops", {"stop_id": "P1"}, "supports the entities agency, routes"),
    ("agency", {"agency_id": "unknown"}, "nothing matches"),
    ("routes", {"unknown": "*"}, "unknown column unknown of entity routes"),
])
def test_rejects_retaining_without_changing_the_feed(database, entity, match, message):
    before = _first_columns(database)

    with pytest.raises(ValueError, match=message):
        _retain(entity, match).apply(database)

    assert _first_columns(database) == before
