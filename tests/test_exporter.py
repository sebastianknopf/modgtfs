import json
import sqlite3
from contextlib import closing
from zipfile import ZipFile

import pytest

from modgtfs.gtfs.exporter import GtfsExporter, GtfsExportError


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as connection:
        yield connection


def test_exports_only_prefixed_tables(tmp_path, database):
    database.execute('CREATE TABLE gtfs_stops (stop_id TEXT, "custom column" TEXT)')
    database.execute("INSERT INTO gtfs_stops VALUES ('001', ?)", ('München, "Hbf"\nNord',))
    database.execute("INSERT INTO gtfs_stops VALUES ('002', NULL)")
    database.execute("CREATE TABLE gtfs_empty (value TEXT)")
    database.execute("CREATE TABLE other (value TEXT)")
    destination = tmp_path / "feed.zip"

    GtfsExporter().export_archive(database, destination)

    with ZipFile(destination) as archive:
        assert set(archive.namelist()) == {"stops.txt", "empty.txt"}
        assert archive.read("stops.txt").decode("utf-8") == (
            'stop_id,custom column\r\n001,"München, ""Hbf""\nNord"\r\n002,\r\n'
        )
        assert archive.read("empty.txt") == b"value\r\n"


def test_exports_locations_as_geojson(tmp_path, database):
    database.execute("CREATE TABLE gtfs_locations (id, type, properties, geometry)")
    database.execute("INSERT INTO gtfs_locations VALUES ('zone', 'Feature', NULL, ?)", ('{"type":"Polygon"}',))
    destination = tmp_path / "feed.zip"

    GtfsExporter().export_archive(database, destination)

    with ZipFile(destination) as archive:
        assert json.loads(archive.read("locations.geojson")) == {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "id": "zone", "geometry": {"type": "Polygon"}}],
        }


@pytest.mark.parametrize("statement", [
    "CREATE TABLE other (value TEXT)",
    "CREATE TABLE gtfs_locations (unexpected TEXT)",
])
def test_failed_export_keeps_existing_output(tmp_path, database, statement):
    database.execute(statement)
    destination = tmp_path / "feed.zip"
    destination.write_bytes(b"existing")

    with pytest.raises(GtfsExportError):
        GtfsExporter().export_archive(database, destination)

    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [destination]
