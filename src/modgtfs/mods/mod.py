"""Read, validate and execute mod files."""
import logging
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, Self

import yaml

from modgtfs.mods.action_add import AddAction
from modgtfs.mods.action_combine import CombineAction
from modgtfs.mods.action_remove import RemoveAction
from modgtfs.mods.action_retain import RetainAction
from modgtfs.mods.action_update import UpdateAction
from modgtfs.mods.base_action import (
    COMBINE_OPTIONS,
    DEFAULT_OPTIONS,
    OPTION_ACTIONS,
    RETAIN_OPTIONS,
    ActionDefinition,
    BaseAction,
)

LOGGER = logging.getLogger(__name__)

ACTION_TYPES = ("ADD", "UPDATE", "REMOVE", "RETAIN", "COMBINE")
VALUES_REQUIRED = frozenset({"ADD", "UPDATE"})
MATCH_ALLOWED = frozenset({"UPDATE", "REMOVE", "RETAIN"})
MATCH_REQUIRED = frozenset({"RETAIN"})


class ModError(Exception):
    """A mod is invalid or cannot be executed."""


class _ModLoader(yaml.BaseLoader):
    """Load all scalars as text, as GTFS values are text, and reject duplicate keys."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise yaml.constructor.ConstructorError(None, None, "found duplicate key", node.start_mark)

        return mapping


def _check_keys(data: Any, context: str, required: tuple[str, ...], optional: tuple[str, ...]) -> None:
    if not isinstance(data, dict):
        raise ModError(f"{context} must be a mapping")

    missing = [key for key in required if key not in data]
    if missing:
        raise ModError(f"{context}: missing {', '.join(missing)}")

    unknown = [key for key in data if key not in required + optional]
    if unknown:
        raise ModError(f"{context}: unknown {', '.join(unknown)}")


def _text(data: dict, key: str, context: str) -> str:
    value = data[key]
    if not isinstance(value, str) or not value.strip():
        raise ModError(f"{context}: {key} must be a non-empty text")

    return value


def _columns(data: dict, key: str, context: str) -> dict[str, str]:
    if key not in data:
        return {}

    columns = data[key]
    if (not isinstance(columns, dict) or not columns
            or not all(name and isinstance(value, str) for name, value in columns.items())):
        raise ModError(f"{context}: {key} must be a non-empty mapping of column names to values")

    return columns


def _options(data: dict, action: str, context: str) -> dict[str, bool]:
    options = data.get("options") or {}
    if not isinstance(options, dict):
        raise ModError(f"{context}: options must be a mapping")

    if action in OPTION_ACTIONS:
        available = DEFAULT_OPTIONS
    else:
        available = {"RETAIN": RETAIN_OPTIONS, "COMBINE": COMBINE_OPTIONS}.get(action, {})
    
    unknown = [name for name in options if name not in available]
    if unknown:
        raise ModError(f"{context}: unknown option {', '.join(unknown)} for {action}")

    parsed = dict(available)
    for name, value in options.items():
        if not isinstance(value, str) or value.lower() not in ("true", "false"):
            raise ModError(f"{context}: option {name} must be true or false")

        parsed[name] = value.lower() == "true"

    return parsed


def _parse_combine(data: dict, context: str, directory: Path) -> ActionDefinition:
    _check_keys(data, context, required=("id", "action", "filename"), optional=("identification", "options"))

    identification = data.get("identification") or {}
    if (not isinstance(identification, dict)
            or not all(isinstance(criteria, str) for criteria in identification.values())):
        raise ModError(f"{context}: identification must be a mapping of entities to comma-separated criteria")

    return ActionDefinition(
        id=_text(data, "id", context),
        action="COMBINE",
        options=_options(data, "COMBINE", context),
        # relative file names refer to the directory of the mod file
        filename=directory / _text(data, "filename", context),
        identification={
            entity: tuple(criterion.strip() for criterion in criteria.split(","))
            for entity, criteria in identification.items()
        },
    )


def _parse_action(data: Any, number: int, directory: Path) -> ActionDefinition:
    context = f"action {number}"
    if isinstance(data, dict) and data.get("action") == "COMBINE":
        return _parse_combine(data, context, directory)

    _check_keys(data, context, required=("id", "action", "entity"), optional=("values", "match", "options"))

    action = _text(data, "action", context)
    if action not in ACTION_TYPES:
        raise ModError(f"{context}: unknown action type {action}, expected one of {', '.join(ACTION_TYPES)}")

    for key, types in (("values", VALUES_REQUIRED), ("match", MATCH_REQUIRED)):
        if action in types and key not in data:
            raise ModError(f"{context}: {action} requires {key}")

    if "match" in data and action not in MATCH_ALLOWED:
        raise ModError(f"{context}: match is not allowed for {action}")

    return ActionDefinition(
        id=_text(data, "id", context),
        action=action,
        entity=_text(data, "entity", context),
        values=_columns(data, "values", context),
        match=_columns(data, "match", context),
        options=_options(data, action, context),
    )


class Mod:
    """A mod read from a YAML file, executing its actions in the given order."""

    # implementation of each action type
    action_classes: ClassVar[Mapping[str, type[BaseAction]]] = {
        "ADD": AddAction,
        "COMBINE": CombineAction,
        "REMOVE": RemoveAction,
        "RETAIN": RetainAction,
        "UPDATE": UpdateAction,
    }

    def __init__(self, id: str, actions: Sequence[ActionDefinition], description: str = "") -> None:
        self.id = id
        self.description = description
        self.actions = tuple(actions)
        
        # created here so that implementations can reject their definition before anything is executed
        self._steps: list[tuple[list[ActionDefinition], BaseAction | None]] = []
        
        combined_steps: dict[str, tuple[list[ActionDefinition], BaseAction]] = {}
        for definition in self.actions:
            action_class = self.action_classes.get(definition.action)
            action = action_class(definition) if action_class else None

            if definition.action in combined_steps:
                definitions, first_action = combined_steps[definition.action]
                definitions.append(definition)
                first_action.combine(action)
                
                continue

            step = ([definition], action)
            self._steps.append(step)
            if action is not None and action.combinable:
                combined_steps[definition.action] = step

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read and validate a mod file, raising ModError if it is invalid."""
        try:
            data = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=_ModLoader)

            _check_keys(data, "mod", required=("id", "actions"), optional=("description",))
            if not isinstance(data["actions"], list) or not data["actions"]:
                raise ModError("mod: actions must be a non-empty list")
            if not isinstance(data.get("description", ""), str):
                raise ModError("mod: description must be a text")

            return cls(
                _text(data, "id", "mod"),
                [_parse_action(action, number, path.parent) for number, action in enumerate(data["actions"], start=1)],
                data.get("description", ""),
            )
        
        except (OSError, ValueError, yaml.YAMLError, ModError) as exc:
            raise ModError(f"invalid mod file {path}: {exc}") from exc

    def execute(self, database: sqlite3.Connection) -> None:
        LOGGER.info("running mod %s", self.id)

        for definitions, action in self._steps:
            action_ids = ", ".join(definition.id for definition in definitions)
            LOGGER.info("applying action %s", action_ids)
            
            if action is None:
                LOGGER.warning("action type %s is not implemented yet, skipping", definitions[0].action)
            else:
                try:
                    action.apply(database)
                except ValueError as exc:
                    raise ModError(f"mod {self.id}, action {action_ids}: {exc}") from exc
