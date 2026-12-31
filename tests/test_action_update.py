import sqlite3
from contextlib import closing

import pytest

from modgtfs.mods.action_update import UpdateAction
from modgtfs.mods.base_action import ActionDefinition
from modgtfs.mods.mod import Mod, ModError

STOPS = [("de:1", "Main", "x"), ("de:2", "Main", ""), ("at:3", "Side", None)]


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE gtfs_stops (stop_id TEXT, stop_name TEXT, stop_desc TEXT)")
        connection.executemany("INSERT INTO gtfs_stops VALUES (?, ?, ?)", STOPS)
        yield connection


def _update(values, match=None, entity="stops", **options):
    return UpdateAction(ActionDefinition("a", "UPDATE", entity, values, match or {}, options))


def _rows(database):
    return database.execute("SELECT * FROM gtfs_stops").fetchall()


@pytest.mark.parametrize("match, updated", [
    ({"stop_id": "de:*"}, ["de:1", "de:2"]),
    ({"stop_name": "Main", "stop_desc": ""}, ["de:2"]),
    ({"stop_id": "unknown"}, []),
    (None, ["de:1", "de:2", "at:3"]),
])
def test_updates_matching_rows(database, match, updated):
    _update({"stop_name": 'New "name"', "stop_desc": "*"}, match).apply(database)

    assert _rows(database) == [
        (stop_id, 'New "name"', "*") if stop_id in updated else (stop_id, name, description)
        for stop_id, name, description in STOPS
    ]


@pytest.mark.parametrize("values, match, entity, message", [
    ({"level_id": "1"}, None, "levels", "unknown entity levels"),
    ({"zone_id": "Z"}, None, "stops", "unknown column zone_id"),
    ({"stop_name": "N"}, {"zone_id": "*"}, "stops", "unknown column zone_id"),
])
def test_unknown_entity_or_column_fails_by_default(database, values, match, entity, message):
    with pytest.raises(ValueError, match=message):
        _update(values, match, entity).apply(database)

    assert _rows(database) == STOPS


def test_creates_columns_if_allowed(database):
    _update({"zone_id": "Z"}, {"stop_id": "at:3"}, create_column_if_not_exists=True).apply(database)

    assert [row[3] for row in _rows(database)] == [None, None, "Z"]


def test_creates_an_empty_entity_if_allowed(database):
    action = _update({"level_name": "L"}, {"level_id": "1"}, "levels", create_entity_if_not_exists=True)

    action.apply(database)

    assert action.columns(database) == ["level_name"]
    assert database.execute("SELECT * FROM gtfs_levels").fetchall() == []


def test_removes_empty_columns_and_entity_if_allowed(database):
    action = _update({"stop_desc": ""}, remove_column_if_null_or_empty=True)
    action.apply(database)
    assert action.columns(database) == ["stop_id", "stop_name"]

    database.execute("DELETE FROM gtfs_stops")
    action = _update({"stop_name": "N"}, remove_entity_if_empty=True)
    action.apply(database)
    assert action.columns(database) == []


@pytest.mark.parametrize("match, entity, warned", [
    ({"stop_id": "de:1"}, "stops", False),
    ({"stop_id": "unknown"}, "stops", True),
    (None, "levels", True),
])
def test_warns_if_no_row_is_updated(database, caplog, match, entity, warned):
    _update({"stop_name": "N"}, match, entity, create_entity_if_not_exists=True).apply(database)

    assert (f"no matching rows updated in entity {entity}" in caplog.messages) is warned


def test_evaluates_expressions_with_the_values_before_the_update(database):
    _update({"stop_id": "{stop_name}-{stop_id}", "stop_name": "{stop_id[-1]}{stop_desc}"}, {"stop_id": "*:*"}).apply(
        database
    )

    assert _rows(database) == [("Main-de:1", "1x", "x"), ("Main-de:2", "2", ""), ("Side-at:3", "3", None)]


@pytest.mark.parametrize("value, message", [
    ("{unknown}", "unknown column unknown"),
    # fails for the second row only
    ("{stop_desc[0]}", "out of range"),
])
def test_failing_expressions_do_not_change_any_row(database, value, message):
    with pytest.raises(ValueError, match=message):
        _update({"stop_name": value}).apply(database)

    assert _rows(database) == STOPS


def test_rejects_a_mod_with_a_forbidden_expression(tmp_path):
    path = tmp_path / "update.mod"
    path.write_text(
        "id: m\nactions:\n  - {id: a, action: UPDATE, entity: stops, values: {stop_name: '{open(1)}'}}\n",
        encoding="utf-8",
    )

    with pytest.raises(ModError, match="invalid expression"):
        Mod.load(path)


def test_is_applied_by_a_mod(tmp_path, database):
    path = tmp_path / "update.mod"
    path.write_text(
        "id: m\nactions:\n  - {id: a, action: UPDATE, entity: stops, values: {stop_name: N}, match: {stop_id: de:1}}\n",
        encoding="utf-8",
    )

    Mod.load(path).execute(database)

    assert [row[1] for row in _rows(database)] == ["N", "Main", "Side"]
