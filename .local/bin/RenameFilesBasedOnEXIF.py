#!/usr/bin/env python3
"""Rename media files after the oldest capture date found in their metadata.

Dates are read with ExifTool, so anything ExifTool understands (JPEG, HEIC,
RAW, MP4, MOV, ...) will work. Each file is renamed to its oldest valid date,
e.g. ``2023_07_01_14_03_22.jpg``. Name collisions are resolved by appending
``_1``, ``_2``, ... so nothing is ever overwritten.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

log = logging.getLogger("RenameFilesBasedOnEXIF.py")

# Metadata tags inspected, in no particular order (the oldest valid one wins).
DATE_TAGS = ("DateTimeOriginal", "CreateDate", "MediaCreateDate", "CreationDate")

EXIF_DATE_FORMAT = "%Y:%m:%d %H:%M:%S"
DEFAULT_NAME_FORMAT = "%Y_%m_%d_%H_%M_%S"

# Trailing UTC offset ("+02:00", "-05:00") or "Z"; and fractional seconds.
TZ_SUFFIX_RE = re.compile(r"(?:Z|[+-]\d\d:\d\d)$")
SUBSEC_RE = re.compile(r"\.\d+$")

# Keep each exiftool command line comfortably below OS limits.
CHUNK_SIZE = 500


# --------------------------------------------------------------------------- #
# Metadata handling
# --------------------------------------------------------------------------- #
def check_exiftool() -> None:
    """Exit with an error message if exiftool is not installed."""
    if shutil.which("exiftool") is None:
        log.error("exiftool not found in PATH (see https://exiftool.org)")
        sys.exit(2)


def parse_exif_date(value: object, min_year: int) -> Optional[datetime]:
    """Convert an ExifTool date string to a naive datetime.

    Returns None for missing, malformed or implausible values (such as
    ``0000:00:00 00:00:00`` or the 1904 QuickTime epoch).
    """
    if not isinstance(value, str):
        return None
    text = TZ_SUFFIX_RE.sub("", value.strip())
    text = SUBSEC_RE.sub("", text)
    try:
        parsed = datetime.strptime(text, EXIF_DATE_FORMAT)
    except ValueError:
        return None
    return parsed if parsed.year >= min_year else None


def read_metadata(files: list[Path], quicktime_utc: bool) -> list[dict]:
    """Run exiftool on ``files`` and return its JSON records."""
    records: list[dict] = []
    for start in range(0, len(files), CHUNK_SIZE):
        chunk = files[start:start + CHUNK_SIZE]
        cmd = ["exiftool", "-j"]
        if quicktime_utc:
            cmd += ["-api", "QuickTimeUTC=1"]
        cmd += [f"-{tag}" for tag in DATE_TAGS]
        # Absolute paths can never be mistaken for exiftool options.
        cmd += [str(p.absolute()) for p in chunk]

        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        if proc.stderr.strip():
            log.warning("exiftool: %s", proc.stderr.strip())
        if not proc.stdout.strip():
            log.error("exiftool returned no data (exit code %d)", proc.returncode)
            sys.exit(1)
        records.extend(json.loads(proc.stdout))
    return records


def oldest_date(record: dict, min_year: int) -> Optional[datetime]:
    """Return the oldest valid date in an exiftool record, if any."""
    dates = {}
    for tag in DATE_TAGS:
        parsed = parse_exif_date(record.get(tag), min_year)
        if parsed is not None:
            dates[tag] = parsed
    log.debug("%s: %s", record.get("SourceFile"),
              {t: d.isoformat(sep=" ") for t, d in dates.items()})
    return min(dates.values()) if dates else None


# --------------------------------------------------------------------------- #
# Planning and executing renames
# --------------------------------------------------------------------------- #
def unique_target(src: Path, stem: str, taken: set[Path]) -> Path:
    """Pick a destination name that does not collide with anything."""
    candidate = src.with_name(f"{stem}{src.suffix}")
    counter = 0
    while candidate != src and (candidate in taken or candidate.exists()):
        counter += 1
        candidate = src.with_name(f"{stem}_{counter}{src.suffix}")
    taken.add(candidate)
    return candidate


def plan_renames(records: Iterable[dict], name_format: str,
                 min_year: int) -> list[tuple[Path, Path]]:
    """Return a list of (source, destination) pairs; unchanged names omitted."""
    plan: list[tuple[Path, Path]] = []
    taken: set[Path] = set()
    for record in sorted(records, key=lambda r: r["SourceFile"]):
        src = Path(record["SourceFile"])
        date = oldest_date(record, min_year)
        if date is None:
            log.warning("%s: no usable date found, skipping", src.name)
            continue
        dst = unique_target(src, date.strftime(name_format), taken)
        if dst != src:
            plan.append((src, dst))
    return plan


def collect_files(paths: list[str]) -> list[Path]:
    """Resolve CLI arguments to a list of regular files."""
    if not paths:
        return sorted(p for p in Path.cwd().iterdir()
                      if p.is_file() and not p.name.startswith("."))
    files = []
    for name in paths:
        path = Path(name)
        if path.is_file():
            files.append(path)
        else:
            log.warning("%s: not a regular file, skipping", name)
    return files


def confirm(count: int) -> bool:
    try:
        answer = input(f"Rename {count} file(s)? [y/N]: ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="RenameFilesBasedOnEXIF.py",
        description="Rename files after the oldest date found in their "
                    "metadata (via exiftool).",
        epilog=(
            "Notes:\n"
            "  Video files (MP4/MOV) store their timestamps in UTC, while photo\n"
            "  timestamps are camera-local time. By default the script asks\n"
            "  exiftool to convert video times to this computer's local time\n"
            "  (QuickTimeUTC) so both are comparable. Use --no-quicktime-utc\n"
            "  to disable that.\n\n"
            "Examples:\n"
            "  RenameFilesBasedOnEXIF.py --dry-run                 preview for current directory\n"
            "  RenameFilesBasedOnEXIF.py -y *.jpg *.mp4            rename without prompting\n"
            "  RenameFilesBasedOnEXIF.py -f '%%Y-%%m-%%d_%%H%%M%%S' IMG_*.HEIC\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("files", nargs="*", metavar="FILE",
                        help="files to rename (default: all non-hidden files "
                             "in the current directory)")
    parser.add_argument("-n", "--dry-run", action="store_true",
                        help="show what would be renamed, change nothing")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="do not ask for confirmation")
    parser.add_argument("-f", "--format", default=DEFAULT_NAME_FORMAT,
                        metavar="STRFTIME",
                        help="new file name format, without extension "
                             "(default: %(default)s)")
    parser.add_argument("--no-quicktime-utc", dest="quicktime_utc",
                        action="store_false",
                        help="do not convert video timestamps from UTC to "
                             "local time")
    parser.add_argument("--min-year", type=int, default=1980, metavar="YEAR",
                        help="ignore dates before this year, e.g. unset "
                             "camera clocks or 1904 epoch (default: %(default)s)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show every date candidate found per file")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s: %(message)s")

    try:
        datetime.now().strftime(args.format)
    except ValueError as exc:
        log.error("invalid --format: %s", exc)
        return 2

    check_exiftool()

    files = collect_files(args.files)
    if not files:
        log.error("no files to process")
        return 1

    records = read_metadata(files, args.quicktime_utc)
    plan = plan_renames(records, args.format, args.min_year)
    if not plan:
        print("Nothing to rename.")
        return 0

    for src, dst in plan:
        print(f"{src.name} -> {dst.name}")

    if args.dry_run:
        return 0
    if not args.yes and not confirm(len(plan)):
        print("Aborted.")
        return 1

    failures = 0
    for src, dst in plan:
        try:
            shutil.move(src, dst)
        except OSError as exc:
            log.error("%s: %s", src.name, exc)
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
