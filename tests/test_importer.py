import sqlite3
from contextlib import closing
from zipfile import ZipFile

import pytest

from modgtfs.gtfs.importer import GtfsImporter, GtfsImportError


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as connection:
        yield connection


def _feed(path, files):
    with ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)

    return path


def _tables(database):
    return {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_imports_all_files_into_prefixed_tables(tmp_path, database):
    source = _feed(tmp_path / "feed.zip", {
        "stops.txt": '\ufeffstop_id,stop_name,custom column\r\n001,"Main, ""Central""",x\r\n\r\n002\r\n',
        "custom.txt": "value\n",
        "locations.geojson": '{"type":"FeatureCollection","features":[{"type":"Feature","id":"zone",'
                             '"properties":{},"geometry":{"type":"Polygon","coordinates":[]}}]}',
        "readme.md": "ignored",
    })

    GtfsImporter().import_archive(source, database)

    assert _tables(database) == {"gtfs_stops", "gtfs_custom", "gtfs_locations"}
    cursor = database.execute("SELECT * FROM gtfs_stops")
    assert [column[0] for column in cursor.description] == ["stop_id", "stop_name", "custom column"]
    assert cursor.fetchall() == [("001", 'Main, "Central"', "x"), ("002", "", "")]
    assert database.execute("SELECT * FROM gtfs_custom").fetchall() == []
    assert database.execute("SELECT id, type, properties FROM gtfs_locations").fetchall() == [("zone", "Feature", "{}")]


@pytest.mark.parametrize("content", ["a,a\n1,2\n", "a\n1,2\n", 'a\n"1"2\n', b"a\n\xff\n"])
def test_invalid_file_rolls_back_the_import(tmp_path, database, content):
    source = _feed(tmp_path / "feed.zip", {"agency.txt": "agency_id\n1\n", "stops.txt": content})

    with pytest.raises(GtfsImportError):
        GtfsImporter().import_archive(source, database)

    assert _tables(database) == set()


@pytest.mark.parametrize("files", [None, {"folder/stops.txt": "stop_id\n1\n"}])
def test_missing_feed_or_tables_are_rejected(tmp_path, database, files):
    source = tmp_path / "feed.zip"
    if files is not None:
        _feed(source, files)

    with pytest.raises(GtfsImportError):
        GtfsImporter().import_archive(source, database)
