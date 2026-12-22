"""Type the LUKS passphrase at the installed system's boot prompt.

The installer asks how the disk should unlock and defaults to a
passphrase, so the machine that comes back after the install waits for one
before it can reach a desktop. Nothing typed it, and the desktop wait saw
a black screen for its whole 90-minute deadline.

The prompt is drawn by the initramfs on the framebuffer, not the serial
console, so this waits for the screen to stop being the loader menu rather
than matching text: any non-black, non-menu screen that stays up at this
point in the boot is the passphrase prompt, and typing into a screen that
is already past it costs nothing - the characters land on a tty nobody
reads. Typing too early is not free: the loader menu swallows the
passphrase, and the prompt after it then waits for ever.

Typed on the installed system's keymap, `de`: sd-vconsole sets it in the
initramfs. install.py typed the same keys into the installer, so a layout
that differed between the two fails here.
"""

import sys
import time

sys.path.insert(0, "/vm")
from qmp import PASSWORD, Qmp


def darkness(raw):
    """Share of the framebuffer that is effectively black."""
    body = raw[raw.index(b"255\n") + 4 :]
    pixels = [body[i : i + 3] for i in range(0, len(body) - 2, 3)]
    if not pixels:
        return 1.0
    return sum(1 for p in pixels if max(p) < 24) / len(pixels)


def has_bar(raw):
    """Whether a solid bright bar is on screen, as the loader menu draws.

    systemd-boot highlights the selected entry across the width of the
    menu, 576 pixels at 1280x800. Console text has no unbroken run longer
    than a glyph or two.
    """
    body = raw[raw.index(b"255\n") + 4 :]
    run, last = 0, None
    for i in range(0, len(body) - 2, 3):
        pixel = body[i : i + 3]
        run = run + 1 if pixel == last else 1
        last = pixel
        if run >= 100 and max(pixel) >= 100:
            return True
    return False


def main():
    q = Qmp()

    # The loader menu counts down, then the kernel takes the console and
    # the screen goes black until the initramfs draws its prompt. Wait for
    # something other than the menu to be on it, twice running: a prompt
    # stays until it is answered, and a screen on its way to one does not.
    deadline = time.time() + 300
    seen = 0
    while time.time() < deadline:
        time.sleep(5)
        with open(q.shot("unlock-probe"), "rb") as handle:
            raw = handle.read()
        # a passphrase prompt is a line or two of text on black; a fully
        # black screen is the gap between the loader and the initramfs
        seen = seen + 1 if darkness(raw) < 0.999 and not has_bar(raw) else 0
        if seen >= 2:
            q.shot("unlock-prompt")
            q.type_de(PASSWORD)
            q.key("ret")
            print("typed the passphrase", flush=True)
            return 0
    print("no passphrase prompt appeared", flush=True)

    # Type it anyway. A TPM-unlocked machine shows no prompt and the
    # characters land on a tty nobody reads, which costs nothing. But an
    # invisible prompt takes them and the boot continues - and that is the
    # difference between "the prompt is drawn where nothing shows it" and
    # "the initramfs never asked", which a black frame alone cannot tell
    # apart (#86).
    #
    # That was a plymouth splash answering `plymouth --ping` and rendering
    # nothing, so the encrypt hook skipped its own console fallback. The
    # splash is gone (#106), but the distinction is still worth keeping:
    # any boot that waits on a secret without showing it looks identical
    # to one that hung.
    q.type_de(PASSWORD)
    q.key("ret")
    print("typed it blind, in case the prompt is drawn but not visible", flush=True)

    # Not a failure either way: the desktop wait after this decides the
    # test, and it now reports a frozen screen rather than waiting out the
    # clock.
    return 0


if __name__ == "__main__":
    sys.exit(main())
