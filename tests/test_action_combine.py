import sqlite3
from contextlib import closing
from zipfile import ZipFile

import pytest

from modgtfs.mods.action_combine import CombineAction
from modgtfs.mods.base_action import ActionDefinition
from modgtfs.mods.mod import Mod, ModError

# weekday services: WEEK is active on the same days as the dates of DATES
FEED = {
    "agency": "agency_id,agency_name\nA1,One\n",
    "stops": "stop_id,stop_name\nP1,First\nP2,Second\n",
    "routes": "route_id,agency_id\nR1,A1\n",
    "calendar": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                "WEEK,1,0,0,0,0,0,0,20260105,20260112\n",
    "trips": "trip_id,route_id,service_id,shape_id\nT1,R1,WEEK,SH1\n",
    "stop_times": "trip_id,stop_id,stop_sequence\nT1,P1,1\nT1,P2,2\n",
    "shapes": "shape_id,shape_pt_lat,shape_pt_sequence\nSH1,1,1\n",
    "transfers": "from_stop_id,to_stop_id,transfer_type\nP1,P2,2\n",
    "feed_info": "feed_publisher_name\nExisting\n",
}
ADDITIONAL = {
    "agency": "agency_id,agency_name\nA1,Other\n",
    # P3 is new, P1 and P2 collide
    "stops": "stop_id,stop_name,platform_code\nP1,First,1\nP2,Another,2\nP3,Third,3\n",
    "routes": "route_id,agency_id\nR1,A1\n",
    "calendar_dates": "service_id,date,exception_type\nDATES,20260105,1\nDATES,20260112,1\nWEEK,20260201,1\n",
    "trips": "trip_id,route_id,service_id,shape_id\nT1,R1,DATES,X1\nT2,R1,WEEK,X2\n",
    "stop_times": "trip_id,stop_id,stop_sequence\nT1,P1,1\nT1,P2,2\nT2,P2,1\nT2,P3,2\n",
    "shapes": "shape_id,shape_pt_lat,shape_pt_sequence\nX1,2,1\nX2,3,1\n",
    "transfers": "from_stop_id,to_stop_id,transfer_type\nP1,P2,3\nP2,P3,0\n",
    "feed_info": "feed_publisher_name\nAdditional\n",
    "translations": "table_name,field_name,language,translation,record_id,record_sub_id,field_value\n"
                    "stops,stop_name,de,Zweiter,P2,,\n",
    "custom": "name,stop_id\nshelter,P2\n",
}


def _write_feed(path, feed):
    with ZipFile(path, "w") as archive:
        for entity, content in feed.items():
            archive.writestr(f"{entity}.txt", content)

    return path


def _database(tmp_path, feed):
    database = sqlite3.connect(":memory:")
    for entity, content in feed.items():
        header, *rows = [line.split(",") for line in content.splitlines()]
        database.execute(f"CREATE TABLE gtfs_{entity} ({', '.join(f'{name} TEXT' for name in header)})")
        database.executemany(f"INSERT INTO gtfs_{entity} VALUES ({', '.join('?' for _ in header)})", rows)

    return database


def _combine(tmp_path, database, additional=ADDITIONAL, identification=None, **options):
    definition = ActionDefinition(
        "a", "COMBINE", options=options, filename=_write_feed(tmp_path / "additional.zip", additional),
        identification={entity: ("id",) for entity in identification or ()},
    )
    CombineAction(definition).apply(database)


def _rows(database, entity, *columns):
    return database.execute(f"SELECT {', '.join(columns)} FROM gtfs_{entity}").fetchall()


@pytest.fixture
def database(tmp_path):
    with closing(_database(tmp_path, FEED)) as connection:
        yield connection


def test_remaps_colliding_ids_and_their_references(tmp_path, database):
    _combine(tmp_path, database)

    stops = dict(_rows(database, "stops", "stop_name", "stop_id"))
    assert stops["Third"] == "P3"
    second = stops["Another"]
    assert second.startswith("stop-") and len(second) == len("stop-") + 8
    routes = [route for route, in _rows(database, "routes", "route_id")]
    agencies = [agency for agency, in _rows(database, "agency", "agency_id")]
    assert routes[1].startswith("route-") and agencies[1].startswith("agency-")
    assert _rows(database, "routes", "agency_id")[1] == (agencies[1],)
    trips = _rows(database, "trips", "trip_id", "route_id")
    assert trips[1][0].startswith("trip-") and trips[1][1] == routes[1]
    assert (trips[1][0], second, "2") in _rows(database, "stop_times", "trip_id", "stop_id", "stop_sequence")
    assert _rows(database, "translations", "record_id") == [(second,)]
    assert _rows(database, "custom", "stop_id") == [(second,)]
    assert _rows(database, "feed_info", "feed_publisher_name") == [("Existing",)]
    assert len(_rows(database, "stops", "stop_id")) == 5


def test_merges_identified_records(tmp_path, database):
    _combine(tmp_path, database, identification=["agencies", "stops", "routes", "trips"])

    assert _rows(database, "agency", "agency_name") == [("One",)]
    assert _rows(database, "routes", "route_id") == [("R1",)]
    assert _rows(database, "stops", "stop_id", "stop_name", "platform_code") == [
        ("P1", "First", None), ("P2", "Second", None), ("P3", "Third", "3"),
    ]
    assert _rows(database, "trips", "trip_id") == [("T1",), ("T2",)]
    assert _rows(database, "stop_times", "trip_id", "stop_id") == [
        ("T1", "P1"), ("T1", "P2"), ("T2", "P2"), ("T2", "P3"),
    ]
    # the transfer of the same stops is already there, and the shape of the merged trip is not needed
    assert _rows(database, "transfers", "from_stop_id", "transfer_type") == [("P1", "2"), ("P2", "0")]
    assert _rows(database, "shapes", "shape_id") == [("SH1",), ("X2",)]


def test_combines_services_with_the_same_days(tmp_path, database):
    _combine(tmp_path, database, identification=["stops", "routes"])

    services = [service for service, in _rows(database, "trips", "service_id")]
    assert services[1] == "WEEK"
    assert services[2].startswith("service-")
    assert _rows(database, "calendar_dates", "service_id", "date") == [(services[2], "20260201")]


def test_keeps_services_apart_if_disabled(tmp_path, database):
    _combine(tmp_path, database, combine_calendar_data=False)

    assert _rows(database, "trips", "service_id")[1] == ("DATES",)
    assert len(_rows(database, "calendar_dates", "service_id")) == 3


@pytest.mark.parametrize("enabled, shape", [(True, "SH1"), (False, "X1")])
def test_reuses_shapes_of_trips_with_the_same_stop_pattern(tmp_path, database, enabled, shape):
    _combine(tmp_path, database, identification=["stops"], combine_shape_data=enabled)

    assert _rows(database, "trips", "shape_id")[1:] == [(shape,), ("X2",)]
    shapes = [value for value, in _rows(database, "shapes", "shape_id")]
    assert shapes == (["SH1", "X2"] if enabled else ["SH1", "X1", "X2"])


def test_fails_on_collisions_without_remapping(tmp_path, database):
    with pytest.raises(ValueError, match="enable remap_colliding_ids"):
        _combine(tmp_path, database, remap_colliding_ids=False)


def test_names_the_agencies_of_feeds_without_agency_id(tmp_path):
    feed = {"agency": "agency_name\nOne\n", "routes": "route_id\nR1\n"}
    additional = {"agency": "agency_name\nTwo\n", "routes": "route_id\nR2\n"}
    with closing(_database(tmp_path, feed)) as database:
        _combine(tmp_path, database, additional)

        agencies = [agency for agency, in _rows(database, "agency", "agency_id")]
        assert len(set(agencies)) == 2
        assert _rows(database, "routes", "agency_id") == [(agencies[0],), (agencies[1],)]


def test_is_applied_by_a_mod_with_a_file_next_to_it(tmp_path, database):
    _write_feed(tmp_path / "additional.zip", ADDITIONAL)
    path = tmp_path / "combine.mod"
    path.write_text("""id: m
actions:
  - id: a
    action: COMBINE
    filename: additional.zip
    identification:
      stops: id
    options:
      combine_shape_data: false
""", encoding="utf-8")

    mod = Mod.load(path)
    mod.execute(database)

    assert mod.actions[0].options == {
        "combine_calendar_data": True, "combine_shape_data": False, "remap_colliding_ids": True,
    }
    assert len(_rows(database, "stops", "stop_id")) == 3


@pytest.mark.parametrize("parameters, message", [
    ("filename: missing.zip", "not found"),
    ("filename: additional.zip, identification: {levels: id}", "supports agencies, stops, routes, trips"),
    ("filename: additional.zip, identification: {stops: 'id,name'}", "supports id only"),
    ("filename: additional.zip, entity: stops", "unknown entity"),
    ("filename: additional.zip, options: {remove_entity_if_empty: true}", "unknown option"),
])
def test_rejects_invalid_parameters(tmp_path, parameters, message):
    _write_feed(tmp_path / "additional.zip", ADDITIONAL)
    path = tmp_path / "combine.mod"
    path.write_text(f"id: m\nactions:\n  - {{id: a, action: COMBINE, {parameters}}}\n", encoding="utf-8")

    with pytest.raises(ModError, match=message):
        Mod.load(path)
