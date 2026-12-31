import logging
import sqlite3
from contextlib import closing

import pytest

from modgtfs.cli import main
from modgtfs.mods.base_action import BaseAction
from modgtfs.mods.mod import Mod, ModError

VALID_MOD = """
id: my-mod
description: Some description
actions:
  - id: first
    action: UPDATE
    entity: stop_times
    values:
      stop_id: 001
      arrival_time: 12:30:00
    match:
      trip_id: "*"
  - id: second
    action: REMOVE
    entity: anything
    match:
      stop_id: "de:*"
"""


def _mod(path, content):
    path.write_text(content, encoding="utf-8")
    return path


def test_loads_mod_with_values_as_text(tmp_path):
    mod = Mod.load(_mod(tmp_path / "valid.mod", VALID_MOD))

    assert (mod.id, mod.description) == ("my-mod", "Some description")
    first, second = mod.actions
    assert (first.id, first.action, first.entity) == ("first", "UPDATE", "stop_times")
    assert first.values == {"stop_id": "001", "arrival_time": "12:30:00"}
    assert first.match == {"trip_id": "*"}
    assert second.values == {}
    assert second.options == {
        "create_entity_if_not_exists": False,
        "create_column_if_not_exists": False,
        "remove_column_if_null_or_empty": False,
        "remove_entity_if_empty": False,
    }


def test_retain_accepts_all_default_options(tmp_path):
    content = _action("action: RETAIN, match: {a: 1}, options: {create_column_if_not_exists: true}").replace(
        "entity: stops", "entity: routes"
    )

    mod = Mod.load(_mod(tmp_path / "valid.mod", content))

    assert mod.actions[0].options["create_column_if_not_exists"] is True
    assert len(mod.actions[0].options) == 4


def test_given_options_override_the_defaults(tmp_path):
    content = _action("action: REMOVE, options: {remove_entity_if_empty: true}")

    mod = Mod.load(_mod(tmp_path / "valid.mod", content))

    assert mod.actions[0].options["remove_entity_if_empty"] is True
    assert mod.actions[0].options["create_entity_if_not_exists"] is False


def _action(body):
    return "id: m\nactions:\n  - {id: a, entity: stops, " + body + "}\n"


@pytest.mark.parametrize("content, message", [
    ("id: [", "invalid mod file"),
    ("- id: m", "mod must be a mapping"),
    ("id: m", "missing actions"),
    ("id: m\nactions: []", "non-empty list"),
    ("id: m\nactions: [text]", "action 1 must be a mapping"),
    (_action("action: DELETE"), "unknown action type DELETE"),
    (_action("action: ADD"), "ADD requires values"),
    (_action("action: ADD, values: {a: 1}, match: {a: 1}"), "match is not allowed"),
    (_action("action: RETAIN"), "RETAIN requires match"),
    (_action("action: REMOVE, match: {}"), "match must be a non-empty mapping"),
    (_action("action: REMOVE, mach: {a: 1}"), "unknown mach"),
    (_action("action: REMOVE, match: {a: 1, a: 2}"), "duplicate key"),
    (_action("action: REMOVE, match: [a]"), "match must be a non-empty mapping"),
    (_action("action: ADD, values: {a: [1]}"), "values must be a non-empty mapping"),
    (_action("action: COMBINE, filename: f.zip"), "unknown entity"),
    ("id: m\nactions:\n  - {id: a, action: COMBINE}\n", "missing filename"),
    ("id: m\nactions:\n  - {id: a, action: COMBINE, filename: f.zip, options: [a]}\n", "options must be a mapping"),
    (_action("action: REMOVE, options: {unknown: true}"), "unknown option unknown"),
    (_action("action: REMOVE, options: {remove_entity_if_empty: yes}"), "must be true or false"),
])
def test_rejects_invalid_mods(tmp_path, content, message):
    with pytest.raises(ModError, match=message):
        Mod.load(_mod(tmp_path / "invalid.mod", content))


@pytest.mark.parametrize("body", ["action: UPDATE, values: {a: 1}", "action: REMOVE"])
def test_update_and_remove_without_match_apply_to_every_row(tmp_path, body):
    mod = Mod.load(_mod(tmp_path / "valid.mod", _action(body)))

    assert mod.actions[0].match == {}


def test_rejects_missing_mod_file(tmp_path):
    with pytest.raises(ModError, match="invalid mod file"):
        Mod.load(tmp_path / "missing.mod")


def test_executes_actions_in_order_and_skips_unimplemented(tmp_path, caplog, monkeypatch):
    applied = []

    class Update(BaseAction):
        def apply(self, database):
            applied.append(self.definition.id)

    monkeypatch.setattr(Mod, "action_classes", {"UPDATE": Update})

    mod = Mod.load(_mod(tmp_path / "valid.mod", VALID_MOD))
    with closing(sqlite3.connect(":memory:")) as database, caplog.at_level(logging.INFO):
        mod.execute(database)

    assert applied == ["first"]
    assert caplog.messages == [
        "running mod my-mod", "applying action first", "applying action second",
        "action type REMOVE is not implemented yet, skipping",
    ]


@pytest.mark.parametrize("rejecting_method, message", [
    ("__init__", "invalid mod file .*: rejected"),
    ("apply", "mod my-mod, action first: rejected"),
])
def test_reports_value_errors_of_actions_as_mod_errors(tmp_path, monkeypatch, rejecting_method, message):
    class Update(BaseAction):
        def apply(self, database):
            pass

    def reject(*args):
        raise ValueError("rejected")

    monkeypatch.setattr(Update, rejecting_method, reject)
    monkeypatch.setattr(Mod, "action_classes", {"UPDATE": Update})
    path = _mod(tmp_path / "valid.mod", VALID_MOD)

    with closing(sqlite3.connect(":memory:")) as database, pytest.raises(ModError, match=message):
        Mod.load(path).execute(database)


def test_invalid_mod_stops_modgtfs_before_processing(tmp_path):
    valid = _mod(tmp_path / "valid.mod", VALID_MOD)
    invalid = _mod(tmp_path / "invalid.mod", "id: m")
    database = tmp_path / "database.db3"

    result = main(["in.zip", str(tmp_path / "out.zip"), "-m", str(valid), "-m", str(invalid), "-d", str(database)])

    assert result == 1
    assert not database.exists()
    assert not (tmp_path / "out.zip").exists()
