import sqlite3
from contextlib import closing

import pytest

from modgtfs.mods.action_add import AddAction
from modgtfs.mods.base_action import ActionDefinition
from modgtfs.mods.mod import Mod


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE gtfs_stops (stop_id TEXT, stop_name TEXT, stop_desc TEXT)")
        connection.execute("INSERT INTO gtfs_stops VALUES ('001', 'A', '')")
        yield connection


def _add(values, entity="stops", **options):
    return AddAction(ActionDefinition("a", "ADD", entity, values, options=options))


def _rows(database, table="gtfs_stops"):
    return database.execute(f"SELECT * FROM {table}").fetchall()


def test_adds_a_row(database):
    _add({"stop_name": 'B "quoted"', "stop_id": "002"}).apply(database)

    assert _rows(database) == [("001", "A", ""), ("002", 'B "quoted"', None)]


@pytest.mark.parametrize("values, entity, message", [
    ({"level_id": "1"}, "levels", "unknown entity levels"),
    ({"stop_id": "002", "zone_id": "Z"}, "stops", "unknown column zone_id"),
])
def test_unknown_entity_or_column_fails_by_default(database, values, entity, message):
    with pytest.raises(ValueError, match=message):
        _add(values, entity).apply(database)

    assert _rows(database) == [("001", "A", "")]


def test_creates_entity_and_columns_if_allowed(database):
    _add({"level_id": "1"}, "levels", create_entity_if_not_exists=True).apply(database)
    _add({"zone_id": "Z"}, create_column_if_not_exists=True).apply(database)

    assert _rows(database, "gtfs_levels") == [("1",)]
    assert _rows(database) == [("001", "A", "", None), (None, None, None, "Z")]


def test_removes_empty_columns_if_allowed(database):
    _add({"stop_id": "002"}, remove_column_if_null_or_empty=True).apply(database)

    assert _rows(database) == [("001", "A"), ("002", None)]


def test_is_applied_by_a_mod(tmp_path, database):
    path = tmp_path / "add.mod"
    path.write_text(
        "id: m\nactions:\n  - {id: a, action: ADD, entity: stops, values: {stop_id: 002}}\n", encoding="utf-8"
    )

    Mod.load(path).execute(database)

    assert _rows(database)[-1] == ("002", None, None)
