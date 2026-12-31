# modgtfs

Simple, version-agnostic modification command line tool for **mod**ifying, enhancing, retaining and combining **GTFS** feeds. 

Typical use cases ...

- Enhance an existing GTFS feed with additional information:
     - Create additional files and fill them with useful values
     - Add details (URLs, colors, extended types, ...) for routes and stops
     - Modify different attribute values
- Remove unwanted / wrong information of a GTFS feed or fix wrong information
- Cut GTFS feeds down to a feed for only a specific agency, a specific route or even certain trips
- Extend a GTFS timetable to [GTFS-Flex](https://gtfs.org/community/extensions/flex/)
- Combine two GTFS feeds by extensive matching

Inspired by [onebusaway-gtfs-modules](https://github.com/OneBusAway/onebusaway-gtfs-modules/).

## Installation

Install the CLI lokally or in your venv by:

```bash
git clone https://github.com/sebastianknopf/modgtfs.git

cd modgtfs
pip install . [-e]
```

## Usage

Call the CLI interface with following command:

```bash
modgtfs -m mods/mod_file_1.yaml -m mods/mod_file_2.yaml ... [-d output/database.db3] [--verbose] input/gtfs.zip output/gtfs.zip
```

The modifications in the mod files are applied in the same sequence as the mod files. Setting a database path using option `-d` makes the temporary SQLite database persistent for further analysis. The input and output feeds must differ from each other.

See more about using the mod files in [docs/manual/mods.md](docs/manual/mods.md).

## License

This project is licensed under the Apache 2.0 license. See [LICENSE](LICENSE.md) for more information.
