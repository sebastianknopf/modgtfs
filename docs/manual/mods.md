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

### General Rules

- Every action needs an `id` and an `action`. `ADD`, `UPDATE`, `REMOVE` and `RETAIN` also need an `entity`, which is the file name without extension, e.g. `stops` for `stops.txt`.
- All mod files are validated before the feed is processed. An invalid mod file (e.g. unknown keys, actions or options) stops modgtfs. An action failing during execution, e.g. because of an unknown column, stops modgtfs too. In both cases, the output file is not written.
- Actions are executed in the order they are written, except for `RETAIN` (see below).
- All values are read as text, so `001` stays `001`. Use `""` for an empty value, as `null` is taken as the text "null".
- Values starting with `*` or `{`, or containing `: ` or ` #`, must be quoted, as these have a special meaning in YAML.

### Matching Rows

`match` selects the rows an action applies to. All listed columns must match. Matching is case sensitive, `*` stands for any text, all other characters are taken literally and `""` matches empty values.

**Note: In `UPDATE` and `REMOVE`, `match` is optional. Without `match`, the action applies to _every row_ of the entity.** `RETAIN` requires `match`, `ADD` does not allow it.

### Options

`ADD`, `UPDATE`, `REMOVE` and `RETAIN` accept the following options, but not every action respects each of them. The values are `true` or `false`, all of them are `false` by default. `COMBINE` has its own options.

| Option | Effect if `true` | Respected By |
|---|---|---|
| `create_entity_if_not_exists` | A missing entity is created with the columns given in `values`. `REMOVE` creates nothing, but does not fail either. | `ADD`, `UPDATE`, `REMOVE` |
| `create_column_if_not_exists` | A missing column in `values` or `match` is added. | `ADD`, `UPDATE`, `REMOVE`, `RETAIN` |
| `remove_column_if_null_or_empty` | Every column of the entity which is empty in all rows is removed. Tables without rows are not changed, and the last column is always kept. | `ADD`, `UPDATE`, `REMOVE` |
| `remove_entity_if_empty` | An entity without rows is removed. | `UPDATE`, `REMOVE`, `RETAIN` |

Without these options, an unknown entity or column is an error.

**Note: With `create_column_if_not_exists`, a typo in `match` is not reported anymore. The misspelled column is added as an empty one, and the patterns `"*"` or `""` then match every row.**

## ADD

Add a value to a certain type of entity. Allows also to add custom entities with custom columns.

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
    create_column_if_not_exists: false
```

The `entity` is the entity type which shall be modified. If it is not an already existing entity in the loaded GTFS feed, it can be implicitly created by setting the option `create_entity_if_not_exists` to `true`. Columns which don't exist yet can be added by setting `create_column_if_not_exists` to `true`.

The `values` are required and taken literally. Columns which are not listed are left empty. **There is no check for duplicates: adding an ID which exists already results in a second row with this ID.**

## UPDATE

Modify an existing entity. Allows also to add custom columns to an existing entity.

See [sample2.yaml](../../mods/sample2.yaml) for a full example.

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

The `entity` is the entity type which shall be modified and `match` defines the columns of the entity, which must match for the objects to be modified. Wildcard is allowed by `*` in the matching column. If a value is set for a non-existing column, this column can be created implicitly by setting `create_column_if_not_exists` to `true`. If a column is completely empty after applying this action, it also can be deleted implicitly when `remove_column_if_null_or_empty` is set to `true`, otherwise it will be exported as empty column. If no row matches, a warning is logged.

### Expressions

In the `UPDATE` action, it is also possible to define python expressions for strings and basic arithmetics in the `values`. Every column of a given entity can be accessed this way. The action sees the column value always _before the update is performed_. For example, the '_Parent' appendix of many global stop IDs in GTFS feeds can be removed by following value definitions:

```yaml
action: UPDATE
entity: stops
values:
    stop_id: '{stop_id.replace("_Parent", "")}'
    parent_station: '{parent_station.replace("_Parent", "")}'
```

**Note: `UPDATE` does not update references.** If an ID like `stop_id` is changed, rows referring to it, e.g. in `stop_times`, `transfers` or `pathways`, keep the old ID and need to be updated by further actions. There is also no check whether the new ID exists already.

- A value may mix text and expressions, e.g. `'DE-{stop_id}'`. Write `{{` and `}}` for literal braces, and quote the whole value.
- Available are text methods like `replace`, `split`, `strip`, `upper` or `zfill`, indexing and slicing, `+ - * / // %`, comparisons, `and` / `or` / `not`, `x if condition else y` and the functions `len`, `int`, `float`, `str`, `round`, `abs`, `min` and `max`. Anything else makes the mod invalid.
- All columns are text. Use `float()` or `int()` for arithmetics, e.g. `'{round(float(stop_lat) + 0.001, 6)}'`.
- A column can only be used if its name is a valid Python identifier, e.g. without spaces.
- If an expression fails for a row, e.g. `int()` of a name, modgtfs stops.
- Expressions are only evaluated in the `values` of `UPDATE`, not in `match` and not in `ADD`.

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

The `entity` is the entity type which shall be modified and `match` defines the columns of the entity, which must match for the objects to be removed. Wildcard is allowed by `*` in the matching column. **Without `match`, all rows are removed.** If a table is completely empty, it can be implicitly deleted by setting `remove_entity_if_empty` to `true`, otherwise it will be exported as empty table. If no row matches, a warning is logged.

**Note: `REMOVE` only removes rows of the given entity, related entries are _not_ removed. For example, removing a route keeps its trips and stop times, which then refer to a missing route. Don't use it to delete a whole route or trip. To keep only certain routes or agencies, use the `RETAIN` action.**

## RETAIN

Tears the GTFS feed down to certain agencies or routes.

See [sample5.yaml](../../mods/sample5.yaml) for a full example.

```yaml
action: RETAIN
entity: routes
match:
    route_id: de:bodo:05*
options:
    remove_entity_if_empty: false
```

The `entity` defines the entity type which shall be used as base for the retention, only `agency` and `routes` are supported. `match` is required and defines the values which shall be retained. By setting `remove_entity_if_empty` to `true` empty tables can be removed implicitly, otherwise they will be exported as empty tables. This also applies to tables which were empty before, but never to `agency`, `routes`, `trips`, `stops` and `stop_times`.

If an action matches nothing, a warning is logged. If none of the `RETAIN` actions matches anything, modgtfs stops.

**Note: If a mod file contains multiple `RETAIN` actions, _all `RETAIN` actions are performed in one step together_. This way, it is possible to tear a feed down to a set of multiple matching entities: everything matched by any of them is retained, and an option set in one of them applies to the whole step.**

**Note: This step is executed at the position of the _first_ `RETAIN` action. All other actions run in their written order, so those written between two `RETAIN` actions run after the step. Entries added by `ADD` before it are removed, if they are not related to the retained entities.**

The combination only applies within one mod file. A `RETAIN` action in a following mod file tears the feed down further.

All other entries which are neither directly nor indirectly related to the retained entities anymore are deleted. The following is kept:

- the parent station of a used stop, and the entrances and nodes of this station
- entries which apply to the whole feed, like fares without rules or attributions without reference
- entries without relation, like `feed_info`
- custom entities, except rows referring to a removed entry by a column named like a GTFS ID, e.g. `route_id`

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

As there's no certain entity to be modified but a second GTFS feed here, the filename of the second GTFS feed is set in `filename`. A relative filename refers to the directory of the mod file.

The key `identification` allows to set identification criteria for certain entities (currently `stops`, `agency`, `routes` and `trips`). Multiple criteria are separated by comma and _all of them_ must match. If an entity is not defined for identification, it will not be merged but just added to the existing feed.

| Option | Effect if `true` |
|---|---|
| `combine_calendar_data` | Services of the additional feed are replaced by existing services with exactly the same service days. |
| `combine_shape_data` | Additional trips having the same stop sequence as an existing trip use the existing shape instead of their own one. This requires the stops to be identified. |
| `remap_colliding_ids` | Entries which are not merged get a new ID if their ID exists already, see below. If `false`, modgtfs stops on the first collision. |

**Note: Colliding IDs for entities without merging are remapped if the option `remap_colliding_ids` is set to `true` (default behaviour). The IDs of the additional objects are then set to `{entity}-{8-chars-hash}`. Without collision, the IDs are taken as they are.**

**Note: As this action has knowledge about the GTFS schema, there might be adaptions required when the GTFS spec is extended or changed.**

**Note: There's no filter for only grabbing certain entities out of the second GTFS feed. Retain the second GTFS feed before, if you only want to take over certain information. Also, when entities are merged from the second feed into the existing feed, attributes _never become overwritten or added_, _the existing feed wins always_!** Empty values of an existing entry are not filled either.

### What Happens to Merged Entries

- Entries of the second feed referring to a merged entry refer to the existing one afterwards. Related entries like transfers or translations are added, unless they exist already.
- The stop times and frequencies of a merged trip are not taken over.
- Columns which only exist in the second feed are added, but remain empty for existing entries.
- The existing `feed_info` is kept, its dates are not extended.
- If an agency has no `agency_id` and is the only one of its feed, an ID is generated, also in the existing feed.

### Limitations

- Only the four entities above can be identified, besides services and shapes by the options. Other entries with an ID, e.g. levels or areas, are added again, even if they are identical.
- Fare zones are not remapped, equal `zone_id` values are treated as the same zone.
- Differing agency time zones are not detected.

### Identification Strategies

Following identification strategies are available:

- **stops** (in every case, the stops must be of the same `location_type`):
    - **id**: must exactly match the existing stop ID
    - **name**: the stop names must be more than 95% similar (Levenshtein distance based)
    - **position**: the stops must be closer than 50m, if multiple stops match, the closest stop wins
- **agency**:
    - **id**: must exactly match the existing agency ID
- **routes**:
    - **id**: must exactly match the existing route ID
    - **short_name**: the route short names must be more than 95% similar (Levenshtein distance based)
    - **long_name**: the route long names must be more than 95% similar (Levenshtein distance based)
    - **type**: must exactly match the existing route type
- **trips**:
    - **id**: must exactly match the existing trip ID
    - **route_id**: must exactly match the route ID (after merging) of the existing trip, this requires `routes` to be identified
    - **start_time**: must match the departure time (or arrival time) of the first stop of the existing trip
    - **start_stop_id**: must exactly match the stop ID (after merging) of the first stop of the existing trip, this requires `stops` to be identified

**Note: The existing trip must run on all effective service days of the additional trip in every case! Otherwise both trips are kept, and on common days the departure appears twice.**

For all strategies applies:

- IDs are case sensitive, only leading and trailing spaces are ignored.
- Names ignore case and repeated spaces. Names with less than 21 characters must be identical apart from that.
- Empty values don't match. Two empty names count as equal only if another criterion identifies the entry.
- If multiple entries match, the most similar name (or the closest position) wins, then the one with the same ID.