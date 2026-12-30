import sqlite3
from contextlib import closing

import pytest

from modgtfs.mods.action_remove import RemoveAction
from modgtfs.mods.base_action import ActionDefinition
from modgtfs.mods.mod import Mod

STOPS = [
    ("de:1", "Main", "x"),
    ("de:2", "Main", ""),
    ("DE:3", "Side?", None),
    ("at:[4]", "Side1", None),
]


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE gtfs_stops (stop_id TEXT, stop_name TEXT, stop_desc TEXT)")
        connection.executemany("INSERT INTO gtfs_stops VALUES (?, ?, ?)", STOPS)
        yield connection


def _remove(match=None, entity="stops", **options):
    return RemoveAction(ActionDefinition("a", "REMOVE", entity, match=match or {}, options=options))


def _ids(database):
    return [row[0] for row in database.execute("SELECT stop_id FROM gtfs_stops")]


@pytest.mark.parametrize("match, remaining", [
    ({"stop_id": "de:1"}, ["de:2", "DE:3", "at:[4]"]),
    ({"stop_id": "de:*"}, ["DE:3", "at:[4]"]),
    ({"stop_name": "Main", "stop_desc": "x"}, ["de:2", "DE:3", "at:[4]"]),
    ({"stop_name": "Side?"}, ["de:1", "de:2", "at:[4]"]),
    ({"stop_id": "*[4]"}, ["de:1", "de:2", "DE:3"]),
    ({"stop_desc": ""}, ["de:1"]),
    ({"stop_desc": "*"}, []),
    ({"stop_id": "unknown"}, ["de:1", "de:2", "DE:3", "at:[4]"]),
    (None, []),
])
def test_removes_matching_rows(database, match, remaining):
    _remove(match).apply(database)

    assert _ids(database) == remaining


@pytest.mark.parametrize("match, entity, message", [
    (None, "levels", "unknown entity levels"),
    ({"zone_id": "*"}, "stops", "unknown column zone_id"),
])
def test_unknown_entity_or_column_fails_by_default(database, match, entity, message):
    with pytest.raises(ValueError, match=message):
        _remove(match, entity).apply(database)

    assert len(_ids(database)) == len(STOPS)


def test_tolerates_unknown_entity_and_column_if_allowed(database):
    _remove(entity="levels", create_entity_if_not_exists=True).apply(database)
    action = _remove({"zone_id": "Z"}, create_column_if_not_exists=True)
    action.apply(database)

    assert database.execute("SELECT name FROM sqlite_master").fetchall() == [("gtfs_stops",)]
    assert "zone_id" in action.columns(database)
    assert len(_ids(database)) == len(STOPS)


def test_removes_empty_columns_and_entity_if_allowed(database):
    action = _remove({"stop_id": "de:1"}, remove_column_if_null_or_empty=True)
    action.apply(database)
    assert action.columns(database) == ["stop_id", "stop_name"]

    action = _remove(remove_entity_if_empty=True)
    action.apply(database)
    assert action.columns(database) == []


@pytest.mark.parametrize("match, entity, warned", [
    ({"stop_id": "de:1"}, "stops", False),
    ({"stop_id": "unknown"}, "stops", True),
    (None, "levels", True),
])
def test_warns_if_no_row_is_removed(database, caplog, match, entity, warned):
    _remove(match, entity, create_entity_if_not_exists=True).apply(database)

    assert (f"no matching rows removed from entity {entity}" in caplog.messages) is warned


def test_is_applied_by_a_mod(tmp_path, database):
    path = tmp_path / "remove.mod"
    path.write_text(
        "id: m\nactions:\n  - {id: a, action: REMOVE, entity: stops, match: {stop_name: Main}}\n", encoding="utf-8"
    )

    Mod.load(path).execute(database)

    assert _ids(database) == ["DE:3", "at:[4]"]
