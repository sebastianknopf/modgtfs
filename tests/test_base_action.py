import sqlite3
from contextlib import closing

import pytest

from modgtfs.mods.base_action import DEFAULT_OPTIONS, ActionDefinition, BaseAction


class Action(BaseAction):
    def apply(self, database):
        pass


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as connection:
        yield connection


def _action(entity="stops", values=None, **options):
    return Action(ActionDefinition("a", "UPDATE", entity, values or {}, options=options))


def test_unknown_entity_and_column_fail_by_default(database):
    with pytest.raises(ValueError, match="unknown entity stops"):
        _action(values={"stop_id": "1"}).ensure_columns(database)

    database.execute("CREATE TABLE gtfs_stops (stop_id TEXT)")

    with pytest.raises(ValueError, match="unknown column stop_name of entity stops"):
        _action(values={"Stop_ID": "1", "stop_name": "A"}).ensure_columns(database)


def test_creates_entity_and_columns(database):
    _action(values={"stop_id": "1"}, create_entity_if_not_exists=True).ensure_columns(database)
    action = _action(values={"stop name": "A"}, create_column_if_not_exists=True)
    action.ensure_columns(database)
    action.ensure_columns(database, ["zone_id"])

    assert action.columns(database) == ["stop_id", "stop name", "zone_id"]


@pytest.mark.parametrize("entity, values, message", [
    ("stops", {}, "without values"),
    ("../stops", {"a": "1"}, "invalid entity name"),
])
def test_rejects_entities_which_cannot_be_created(database, entity, values, message):
    with pytest.raises(ValueError, match=message):
        _action(entity, values, create_entity_if_not_exists=True).ensure_entity(database)


def test_removes_empty_columns(database):
    database.execute("CREATE TABLE gtfs_stops (stop_id TEXT, empty TEXT, mixed TEXT, zero)")
    action = _action(remove_column_if_null_or_empty=True)

    action.remove_empty_columns(database)
    assert len(action.columns(database)) == 4  # a table without rows is not touched

    database.execute("INSERT INTO gtfs_stops VALUES ('1', NULL, '', 0), ('2', '', 'x', 0)")
    _action().remove_empty_columns(database)
    assert len(action.columns(database)) == 4

    action.remove_empty_columns(database)
    assert action.columns(database) == ["stop_id", "mixed", "zero"]


def test_keeps_the_last_column(database):
    database.execute("CREATE TABLE gtfs_stops (a TEXT, b TEXT)")
    database.execute("INSERT INTO gtfs_stops VALUES ('', NULL)")
    action = _action(remove_column_if_null_or_empty=True)

    action.remove_empty_columns(database)

    assert action.columns(database) == ["b"]


def test_removes_entity_only_if_empty(database):
    database.execute("CREATE TABLE gtfs_stops (stop_id TEXT)")
    database.execute("INSERT INTO gtfs_stops VALUES ('1')")
    action = _action(remove_entity_if_empty=True)

    action.remove_empty_entity(database)
    database.execute("DELETE FROM gtfs_stops")
    _action().remove_empty_entity(database)
    assert action.columns(database) == ["stop_id"]

    action.remove_empty_entity(database)
    assert action.columns(database) == []
    action.remove_empty_entity(database)


def test_all_options_are_disabled_by_default():
    assert not any(_action().option(name) for name in DEFAULT_OPTIONS)
