"""Command-line interface."""
import argparse
import logging
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from modgtfs.gtfs.exporter import GtfsExporter, GtfsExportError
from modgtfs.gtfs.importer import GtfsImporter, GtfsImportError
from modgtfs.mods.mod import Mod, ModError

LOGGER = logging.getLogger(__name__)


def _same_path(first: Path, second: Path) -> bool:
    return (first.resolve() == second.resolve()
            or (first.exists() and second.exists() and first.samefile(second)))


@contextmanager
def open_database(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Provide a fresh database, temporary unless a path to retain it is supplied."""
    with TemporaryDirectory(prefix="modgtfs-") as directory:
        if path is None:
            path = Path(directory) / "staging.db3"
        else:
            path.unlink(missing_ok=True)

        with closing(sqlite3.connect(path)) as database:
            yield database
            database.commit()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="modgtfs", description="Modify and enhance existing GTFS feeds")
    parser.add_argument("input", type=Path, help="input GTFS feed")
    parser.add_argument("output", type=Path, help="resulting output GTFS feed")
    parser.add_argument("-m", "--mod", dest="mods", metavar="MOD_FILE", type=Path, action="append", required=True,
                        help="mod file to apply; repeat to apply several mods in the given order")
    parser.add_argument("-d", "--database", type=Path,
                        help="keep the SQLite database at this path (replaces an existing file)")
    parser.add_argument("-v", "--verbose", action="store_true", help="enable debug logging")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if _same_path(args.input, args.output):
        parser.error("input and output paths must differ")
    
    if args.database is not None:
        if any(_same_path(args.database, other) for other in (args.input, args.output, *args.mods)):
            parser.error("database path must differ from input, output and mod paths")

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s: %(message)s")

    LOGGER.debug("input: %s", args.input)
    LOGGER.debug("output: %s", args.output)
    LOGGER.debug("mods: %s", ", ".join(str(mod) for mod in args.mods))
    LOGGER.debug("database: %s", args.database)

    try:
        # load all defined mods and validate them
        mods = [Mod.load(path) for path in args.mods]

        # open database, run import, apply mods, and export results
        with open_database(args.database) as database:
            GtfsImporter().import_archive(args.input, database)
            
            for mod in mods:
                mod.execute(database)
            
            GtfsExporter().export_archive(database, args.output)
    
    except (ModError, GtfsImportError, GtfsExportError, sqlite3.Error, OSError) as exc:
        LOGGER.error("%s", exc)
        return 1

    return 0
