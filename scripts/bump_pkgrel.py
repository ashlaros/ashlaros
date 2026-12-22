#!/usr/bin/env python3
"""Bump a vendored package's pkgrel so a rebuild gets a filename of its own.

Rebuilding a package at an unchanged version cannot be published: the file
name is derived from pkgver-pkgrel, and publish.py refuses to replace an
object that the live database already names, because the worker serves it as
`immutable, max-age=31536000` and a reader mid-upload would get one build's
package with another build's signature. So a toolchain rebuild is a pkgrel
bump, not a mode.

The bump is decimal - 1 becomes 1.1 - which is Arch's own convention for a
rebuild that carries no upstream change. It matters here for a specific
reason: track-upstreams.yml takes upstream's PKGBUILD verbatim, so the next
upstream release sets pkgrel back to a small integer. Integer-bumping to 2
would then collide with upstream's own 2, and vercmp would call the two
equal. 1.1 sorts above 1 and below 2, so an upstream bump always wins.
Verified with vercmp: 1.1 > 1, 2 > 1.1, 1.10 > 1.9.

Authored packages take the same edit for a different reason. Their version
is derived from git history by package_version.py - pkgrel is the count of
commits touching the directory - and the build stamps it over whatever the
PKGBUILD says. So the number written here is never published; what it does is
give the commit something to touch, and that commit is what moves the version.

A package that cannot be bumped is reported and passed over. Stopping at it
left every other broken package unbuilt, week after week: ashlaros-arcade was
refused here and linux-enable-ir-emitter stayed broken behind it.

Prints the names it bumped on stdout, one per line. Exit 0 when that is all of
them, 1 when some were passed over.
"""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class CannotBump(Exception):
    """This package's pkgrel is not one the script can raise."""


PKGREL_RE = re.compile(r"^(pkgrel=)(['\"]?)([0-9.]+)(['\"]?)[ \t]*$", re.MULTILINE)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def next_pkgrel(current: str) -> str:
    """1 -> 1.1, 1.1 -> 1.2, 2.9 -> 2.10.

    Only the fractional part moves: the integer part is upstream's, and
    raising it would shadow the next real upstream release.
    """
    if "." in current:
        whole, fraction = current.split(".", 1)
        # a second dot is not a pkgrel this understands; refusing beats
        # writing a version pacman would order in a way nobody intended
        if "." in fraction:
            raise CannotBump(f"pkgrel={current} has more than one dot")
        return f"{whole}.{int(fraction) + 1}"
    return f"{current}.1"


def bump(directory: Path) -> tuple[str, str]:
    """Rewrite one PKGBUILD's pkgrel, returning (before, after)."""
    pkgbuild = directory / "PKGBUILD"
    if not pkgbuild.is_file():
        raise CannotBump(f"no {directory.relative_to(ROOT)}/PKGBUILD")

    text = pkgbuild.read_text()
    match = PKGREL_RE.search(text)
    if not match:
        raise CannotBump("no pkgrel= line to bump")

    prefix, open_quote, current, close_quote = match.groups()
    updated = next_pkgrel(current)
    pkgbuild.write_text(
        text[: match.start()]
        + f"{prefix}{open_quote}{updated}{close_quote}"
        + text[match.end() :]
    )
    return current, updated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="+", help="package directory names")
    args = parser.parse_args()

    failed = False
    for name in args.package:
        try:
            before, after = bump(ROOT / "packages" / name)
        except CannotBump as exc:
            log(f"{name}: not bumped, {exc}")
            failed = True
            continue
        log(f"{name}: pkgrel {before} -> {after}")
        print(name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
