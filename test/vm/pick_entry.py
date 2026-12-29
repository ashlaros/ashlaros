#!/usr/bin/env python3
"""Pick an entry in the ISO's boot menu by its title.

The first entry is the live desktop, which is what someone booting the
medium gets. The harness wants the one that goes straight to the
installer (#101).

The menu is read off the serial console, where the firmware repeats what
it draws until the kernel takes over. So this knows when the five seconds
of countdown have started, whatever the firmware took to get there, and
which entry is selected rather than how many keys were sent.
"""

import re
import sys
import time

sys.path.insert(0, "/vm")
from qmp import Qmp

SERIAL = "/vm/out/serial.log"

# the selected line is drawn black on light grey, the others on black
SELECTED = re.compile(rb"\x1b\[47m +([^\x1b]*?) +\x1b")


def selected() -> str:
    """The entry the menu drew as selected last, or nothing before it is up."""
    try:
        with open(SERIAL, "rb") as handle:
            found = SELECTED.findall(handle.read())
    except OSError:
        return ""
    return found[-1].decode(errors="replace") if found else ""


def wait_change(was: str, timeout: float) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        now = selected()
        if now and now != was:
            return now
        time.sleep(0.1)
    raise SystemExit(f"pick_entry: the menu stayed on {was or 'nothing'!r}")


def main() -> int:
    title = sys.argv[1]
    q = Qmp()
    now = wait_change("", 180)
    while not now.startswith(title):
        q.key("down")
        # ends here with the last entry's name when the title is not there:
        # the menu does not wrap around
        now = wait_change(now, 10)
    q.key("ret")
    print(f"picked {now!r}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
