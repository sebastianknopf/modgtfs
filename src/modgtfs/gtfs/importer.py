"""Import all tables of a GTFS ZIP archive into SQLite, independent of the GTFS schema."""
import csv
import io
import json
import logging
import sqlite3
import zlib
from collections.abc import Iterator
from pathlib import Path
from zipfile import BadZipFile, ZipFile, ZipInfo

LOGGER = logging.getLogger(__name__)


class GtfsImportError(Exception):
    """The GTFS feed cannot be imported."""


def _quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class GtfsImporter:
    """Import each file of a GTFS feed into a table named after it and prefixed with gtfs_."""

    def import_archive(self, source: Path, database: sqlite3.Connection) -> None:
        """Import all tables of the feed, leaving the database untouched on failure."""
        LOGGER.info("starting import of GTFS feed %s", source)

        try:
            with ZipFile(source) as archive:
                database.execute("SAVEPOINT gtfs_import")
                try:
                    imported = 0
                    for member in archive.infolist():
                        if member.is_dir():
                            continue

                        if "/" not in member.filename and member.filename.lower().endswith(".txt"):
                            imported += self._import_csv(archive, member, database)
                        elif member.filename == "locations.geojson":
                            self._import_locations(archive, member, database)
                            imported += 1
                        else:
                            LOGGER.warning("skipping file %s which is not part of a GTFS feed", member.filename)

                    if not imported:
                        raise GtfsImportError(f"no GTFS tables found in {source}")

                    database.execute("RELEASE SAVEPOINT gtfs_import")
                except BaseException:
                    database.execute("ROLLBACK TO SAVEPOINT gtfs_import")
                    database.execute("RELEASE SAVEPOINT gtfs_import")

                    raise
        except (BadZipFile, zlib.error, csv.Error, sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
            raise GtfsImportError(f"unable to import GTFS feed {source}: {exc}") from exc

        LOGGER.info("completed import of GTFS feed")

    def _import_csv(self, archive: ZipFile, member: ZipInfo, database: sqlite3.Connection) -> bool:
        with archive.open(member) as binary:
            with io.TextIOWrapper(binary, encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream, strict=True)
                header = next(reader, None)
                if not header:
                    LOGGER.warning("skipping file %s without header", member.filename)
                    return False

                LOGGER.info("reading file %s", member.filename)

                table = _quote_identifier("gtfs_" + member.filename[:-4])
                columns = ", ".join(f"{_quote_identifier(name)} TEXT" for name in header)
                database.execute(f"CREATE TABLE {table} ({columns})")
                database.executemany(
                    f"INSERT INTO {table} VALUES ({', '.join('?' for _ in header)})",
                    self._rows(reader, len(header), member.filename),
                )

        return True

    def _rows(self, reader, width: int, filename: str) -> Iterator[list[str]]:
        for row in reader:
            if not row:
                continue

            if any(row[width:]):
                raise GtfsImportError(f"too many values in {filename}, line {reader.line_num}")

            yield row[:width] + [""] * (width - len(row))

    def _import_locations(self, archive: ZipFile, member: ZipInfo, database: sqlite3.Connection) -> None:
        LOGGER.info("reading file %s", member.filename)

        collection = json.loads(archive.read(member).decode("utf-8-sig"))
        features = collection.get("features") if isinstance(collection, dict) else None
        if not isinstance(features, list) or not all(isinstance(feature, dict) for feature in features):
            raise GtfsImportError(f"{member.filename} is not a GeoJSON feature collection")

        # properties and geometry are stored as JSON text, NULL marks an absent member
        database.execute('CREATE TABLE "gtfs_locations" (id, type, properties, geometry)')
        database.executemany('INSERT INTO "gtfs_locations" VALUES (?, ?, ?, ?)', (
            (
                feature.get("id"),
                feature.get("type"),
                *(json.dumps(feature[key]) if key in feature else None for key in ("properties", "geometry")),
            )
            for feature in features
        ))
