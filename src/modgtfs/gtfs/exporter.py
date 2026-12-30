"""Export all gtfs_ tables of a SQLite database into a GTFS ZIP archive, independent of the GTFS schema."""
import csv
import io
import json
import logging
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

LOGGER = logging.getLogger(__name__)


class GtfsExportError(Exception):
    """The GTFS feed cannot be exported."""


class GtfsExporter:
    """Export each table prefixed with gtfs_ into a file of a GTFS feed."""

    def export_archive(self, database: sqlite3.Connection, destination: Path) -> None:
        """Export all GTFS tables, replacing the destination only on success."""
        LOGGER.info("starting GTFS export to %s", destination)

        try:
            tables = [row[0] for row in database.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB 'gtfs_*' ORDER BY name"
            )]

            if not tables:
                raise GtfsExportError("database contains no GTFS tables")

            with TemporaryDirectory(prefix=".gtfs-export-", dir=destination.parent) as directory:
                temporary = Path(directory) / "feed.zip"
                with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
                    for table in tables:
                        if table == "gtfs_locations":
                            self._write_locations(archive, database)
                        else:
                            self._write_csv(archive, database, table)

                os.replace(temporary, destination)
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise GtfsExportError(f"unable to export GTFS feed {destination}: {exc}") from exc

        LOGGER.info("completed export of GTFS feed")

    def _write_csv(self, archive: ZipFile, database: sqlite3.Connection, table: str) -> None:
        filename = table.removeprefix("gtfs_") + ".txt"
        LOGGER.info("writing file %s", filename)

        quoted_table = '"' + table.replace('"', '""') + '"'
        cursor = database.execute(f"SELECT * FROM {quoted_table}")
        with archive.open(filename, "w", force_zip64=True) as binary:
            with io.TextIOWrapper(binary, encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(column[0] for column in cursor.description)
                writer.writerows(cursor)

    def _write_locations(self, archive: ZipFile, database: sqlite3.Connection) -> None:
        LOGGER.info("writing file locations.geojson")

        features = []
        for row in database.execute('SELECT type, id, properties, geometry FROM "gtfs_locations"'):
            feature = {}
            for key, value in zip(("type", "id", "properties", "geometry"), row):
                if value is not None:
                    feature[key] = json.loads(value) if key in ("properties", "geometry") else value

            features.append(feature)

        collection = {"type": "FeatureCollection", "features": features}
        archive.writestr("locations.geojson", json.dumps(collection, ensure_ascii=False, separators=(",", ":")))
