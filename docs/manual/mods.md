# Available Modifications

modgtfs offers different modification actions (mods) which can be combined together in a mod file. Multiple mod files can be applied in the same order as they're handed over as options to modgtfs.

## General Structure

Each mod file has following basic structure:

```yaml
id: informal_mod_id_for_logging
description: Inline description about this mod, what is done, what is the purpose, what is to be aware of...?
actions:
    - id: informal_action_id_for_logging
      action: ADD
      ...
```

See also the example mods in [mods/](../../mods/) directory for reference.

## ADD

Add a value to a certain type of entity. Allows also to add custom entites with custom columns.

See [sample1.yaml](../../mods/sample1.yaml) and [sample3.yaml](../../mods/sample3.yaml) for a full example.

```yaml
action: ADD
entity: stops
values:
    stop_id: de:some:sample:stop:id
    stop_name: Sample Stop
    stop_lat: 0.0
    stop_lon: 0.0
options:
    create_entity_if_not_exists: false
```

The `entitiy` is the entity type which shall be modified. If it is not an already existing entity in the loaded GTFS feed, it can be implicitly created by setting the option `create_entity_if_not_exists` to `true`.

## UPDATE

Modify an existing entity. Allows also to add custom columns to an existing entity.

See [sample1.yaml](../../mods/sample2.yaml) for a full example.

```yaml
action: UPDATE
entity: stops
match:
    stop_id: de:some:sample:stop:id
values:
    stop_name: Updated Sample Stop
options:
    create_column_if_not_exists: false
    remove_column_if_null_or_empty: false
```

The `entitiy` is the entity type which shall be modified and `match` defines the columns of the entity, which must match for the objects to be modified. Wildcard is allowed by `*` in the matching column. If a value is set for a non-existing column, this column can be created implicitly by setting `create_column_if_not_exists` to `true`. If a column is completely empty after applying this action, it also can be delected implicitly when `remove_column_if_null_or_empty` is set to `true`, otherwise it will be exported as empty column.

In the `UPDATE` action, it is also possible to define python expressions for strings and basic arithmetics in the `values`. For example, the '_Parent' appendix of many global stop IDs in GTFS feeds can be replaced by following value definition for `stop_id`:

```yaml
values:
    stop_id: '{{stop_id.replace("_Parent", "")}}
```

Every column of a given entity can be accessed this way. The action sees the column value always _before the update is performed_.

## REMOVE

Remove an existing entity or clear a whole table.

See [sample4.yaml](../../mods/sample4.yaml) for a full example.

```yaml
action: REMOVE
entity: routes
match:
    route_id: de:naldo:*
options:
    remove_entity_if_empty: false
```

The `entitiy` is the entity type which shall be modified and `match` defines the columns of the entity, which must match for the objects to be modified. Wildcard is allowed by `*` in the matching column. If a table is completely empty, it can be implicitly deleted by setting `remove_entity_if_empty` to `true`, otherwise it will be exported as empty table.

**Note: Don't use this action for deleting for example a whole route or a trip with just one action, as modgtfs won't track those changes and also remove related entities. Use the `RETAIN` action for such purposes.**

## RETAIN

Tears the GTFS feed down to a certain agency, route or even trip.

See [sample5.yaml](../../mods/sample5.yaml) for a full example.

```yaml
action: RETAIN
entity: routes
match:
    route_id: de:bodo:05*
options:
    remove_entity_if_empty: false
```

The `entity` defines the entity type which shall be used as base for the retention and `match` defines the values which shall be retained. By setting `remove_entity_if_empty` to `true` empty tables can be removed implicitly, otherwise the will be exported as empty tables.

**Note: If a mod file contains multiple `RETAIN` actions, _all `RETAIN` actions are performed in one step together. This way, it is possible to tear a feed down to a set of multiple matching entities. All other entites which have no direct relation inside the retained feed anymore are deleted (exception: relation-less entities like `feed_info` and custom entities are not deleted).**

**Note: As this action has knowledge about the GTFS schema, there might be adaptions required when the GTFS spec is extended or changed.**

## COMBINE

Combines a second GTFS feed with the existing GTFS feed and tries to merge the second feed as best as possible.

See [sample6.yaml](../../mods/sample6.yaml) for a full example.

```yaml
action: COMBINE
filename: ../input/gtfs_spnv.zip
identification:
    stops: name,position
options:
    combine_calendar_data: true
    combine_shape_data: true
    remap_colliding_ids: true
```

As there's no certain entity to be modified but a second GTFS feed here, the filename of the second GTFS feed is set in `filename`. The key `identification` allows to set identification criteria for certain entities (currently `stops`, `agencies`, `routes` and `trips`). If an entity is not defined for identification, it will not be merged but just added to the existing feed. If `combine_calendar_data` is set to `true` (default), the additional calendars are merged into existing calendars if they have exactly the same service days. If `combine_shape_data` is set to `true` (default), additional trips are checked whether they have the same stop sequence as an existing trip and the existing shape is used instead of the additional shape.

**Note: Colliding IDs for entities without merging are are remapped if the option `remap_colliding_ids` is set to `true` (default behaviour). The IDs of the additional objects are then set to `{entity}-{8-chars-hash}`. Without collision, the IDs are taken as they are.**

**Note: As this action has knowledge about the GTFS schema, there might be adaptions required when the GTFS spec is extended or changed.**

**Note: There's no filter for only grabbing certain entities out of the second GTFS feed. Retain the second GTFS feed before, if you only want to take over certain information. Also, when entities are merged from the second feed into the existing feed, attributes _never become overwritten or added_, _the existing feed wins always_!**

Following identification strategies are available:

- **stops**:
    - **id**: must exactly match the existing stop ID, additionally, the additonal stop must be of the same `location_type`
    - **name**: must match the stop name with at least 95% (Levenshtein distance based)
    - **position**: must be at least in a radius of 50m, if multiple stops match, the closest stop wins
- **agencies**:
    - **id**: must exactly match the existing agency ID
- **routes**:
    - **id**: must exactly match the existing route ID
    - **short_name**: must match the route short name with at least 95% (Levenshtein distance based)
    - **long_name**: must match the route long name with at least 95% (Levenshtein distance based)
    - **type**: must exactly match the existing route type
- **trips**:
    - **id**: must exactly match the existing trip ID
    - **route_id**: must exactly match the route ID (after merging) of the existing trip
    - **start_time**: must match the departure time of the first stop (after merging) of the existing trip
    - **start_stop_id**: must match exactly the stop ID (after merging) of the first stop of the existing trip

**Note: The additional trip must also match the effective service days of the existing trip in every case!**