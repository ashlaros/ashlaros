#!/usr/bin/env python3
"""Publish a build of the browser desktop at /try.

    browser/upload.py WORK        R2_* in the environment, as in scripts/r2.py

Each build gets a directory of its own that never changes, and the page is
replaced last, so a visitor gets either the previous build or this one. The
builds before it stay for a while: a page opened yesterday still starts, and
a machine that is running reads its disk as it goes.
"""

import argparse
import re
import sys

from datetime import UTC, datetime, timedelta
from os import environ
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

KEEP = 3
KEEP_FOR = timedelta(days=2)
STAMP = "%Y%m%d%H%M%S"
# unkernel's parts for node and the command line
NOT_FOR_A_PAGE = {"cli.mjs", "node.mjs", "_chunks/cli-imports.mjs", "_chunks/node.mjs"}
TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json",
    ".mjs": "text/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".md": "text/plain; charset=utf-8",
    "": "text/plain; charset=utf-8",
}


def files(work: Path) -> dict[str, Path]:
    """What a build consists of: the name the page asks for, and the file."""
    found = {}
    for file in (HERE / "page").iterdir():
        if file.name != "index.html":
            found[file.name] = file
    js = work / "js"
    for file in js.rglob("*"):
        name = file.relative_to(js).as_posix()
        if not file.is_file() or name.endswith((".br", ".d.mts")) or name in NOT_FOR_A_PAGE:
            continue
        packed = file.with_name(file.name + ".br")
        found[f"js/{name}"] = packed if packed.exists() else file
    for name in ("desktop.json", "desktop.erofs", "desktop.snap.br"):
        found[f"os/{name.removesuffix('.br')}"] = work / "out" / name
    return found


def page(build: str) -> bytes:
    """The page, told where its build is."""
    text = (HERE / "page/index.html").read_text()
    head = '<meta charset="utf-8">\n'
    if head not in text:
        raise SystemExit("index.html has no place for <base>")
    return text.replace(head, f'{head}<base href="/try/{build}/">\n', 1).encode()


def headers(name: str, file: Path) -> dict[str, str]:
    known = {"ContentType": TYPES.get(Path(name).suffix, "application/octet-stream")}
    if file.suffix == ".br":
        known["ContentEncoding"] = "br"
    return known


def old_builds(names: list[str], now: str) -> list[str]:
    """Which of the directories under try/ to delete.

    Not the newest, and none that someone may still have open.
    """
    since = (datetime.strptime(now, STAMP) - KEEP_FOR).strftime(STAMP)
    builds = sorted(n for n in names if re.fullmatch(r"try/\d{14}/", n))
    return [n for n in builds[:-KEEP] if n < f"try/{since}/"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    args = parser.parse_args()

    # here, so that the rest can be used without boto3
    from r2 import log, s3_client

    build = datetime.now(UTC).strftime(STAMP)
    bucket = environ["R2_BUCKET"]
    s3 = s3_client()

    for name, file in sorted(files(args.work).items()):
        key = f"try/{build}/{name}"
        s3.upload_file(str(file), bucket, key, ExtraArgs=headers(name, file))
        log(f"uploaded {key} ({file.stat().st_size} bytes)")
    s3.put_object(
        Bucket=bucket, Key="try/index.html", Body=page(build), ContentType=TYPES[".html"]
    )
    log(f"/try is now {build}")

    listing = s3.get_paginator("list_objects_v2")
    names = [
        prefix["Prefix"]
        for part in listing.paginate(Bucket=bucket, Prefix="try/", Delimiter="/")
        for prefix in part.get("CommonPrefixes", [])
    ]
    for old in old_builds(names, build):
        for part in listing.paginate(Bucket=bucket, Prefix=old):
            for item in part.get("Contents", []):
                s3.delete_object(Bucket=bucket, Key=item["Key"])
        log(f"deleted {old}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
