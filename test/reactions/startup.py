#!/usr/bin/env python3
"""Does the installed ashlaros-reactions still start, and still see hands?

    startup.py DIR      DIR holds thumb_up.jpg, victory.jpg and fist.jpg,
                        MediaPipe's own sample photos

The service depends on OpenCV's TFLite importer, which changes under it: 5.1
dropped a constant it named and it crashed at startup for six weeks, with
nothing in this repository having changed. So this runs the installed
program against whatever OpenCV pacman just installed.

A runner has neither a camera nor v4l2loopback, so those two are stand-ins.
Everything between them - run(), the models, the trigger, the drawing - is
the program as shipped.
"""

import importlib.machinery
import importlib.util
import os
import sys
import threading
import time
from pathlib import Path

PROGRAM = "/usr/bin/ashlaros-reactions"
FPS = 30
# generous: a runner is slow, and this asks whether it works, not how fast
TIMEOUT = 60


def load():
    loader = importlib.machinery.SourceFileLoader("reactions", PROGRAM)
    spec = importlib.util.spec_from_loader("reactions", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


reactions = load()
import cv2  # noqa: E402  the program puts its own modules on the path first
import numpy as np  # noqa: E402

failures: list[str] = []


def check(what: str, ok: bool, detail: str = ""):
    if not ok:
        failures.append(what)
    print(f"{'ok  ' if ok else 'FAIL'} {what}{f': {detail}' if detail else ''}", flush=True)


def picture(photo: np.ndarray | None) -> np.ndarray:
    frame = np.full((reactions.HEIGHT, reactions.WIDTH, 3), 120, np.uint8)
    if photo is not None:
        h, w = photo.shape[:2]
        top, left = (reactions.HEIGHT - h) // 2, (reactions.WIDTH - w) // 2
        frame[top:top + h, left:left + w] = photo
    return frame


def recognition(photos: dict[str, np.ndarray]):
    """The networks answer what they are known to answer."""
    recogniser = reactions.hands.Hands(reactions.MODELS)
    for name, expected in (("thumb_up", "Thumb_Up"), ("victory", "Victory"),
                           ("fist", None)):
        recogniser.tracked = []
        found = recogniser.process(photos[name])
        check(f"{name} has one hand", len(found) == 1, f"{len(found)} found")
        if len(found) != 1:
            continue
        got = reactions.gestures.single(found[0], reactions.MIN_SCORE)
        check(f"{name} is read as {expected}", got == expected, str(got))
    # Horns, OK, shaka and heart hands are measured in the hand's own
    # metres. OpenCV 4.14 gets those wrong by 27 cm and nothing crashes:
    # the four just never fire. A palm is some 8 cm across.
    recogniser.tracked = []
    found = recogniser.process(photos["thumb_up"])
    if found:
        world, g = found[0].world, reactions.gestures
        palm = 100 * float(np.linalg.norm(world[g.INDEX_MCP] - world[g.PINKY_MCP]))
        check("a palm measures like a palm", 4 < palm < 12, f"{palm:.1f} cm")


def drawing():
    """Every reaction a gesture can ask for draws something."""
    library = reactions.effects.Library(reactions.CACHE, reactions.HEIGHT)
    for name in sorted({*reactions.effects.SINGLE.values(), *reactions.effects.DOUBLE.values()}):
        effect = library.make(name, reactions.WIDTH, reactions.HEIGHT, 640, 400)
        blank, frame = picture(None), picture(None)
        effect.draw(frame, effect.length / 2)
        check(f"{name} draws", bool((frame != blank).any()))


def camera(photo: np.ndarray):
    """A stand-in for cv2.VideoCapture: nobody for a second, then the photo,
    for as long as it takes."""
    empty, shown = picture(None), picture(photo)

    class Camera:
        def __init__(self, *_):
            self.frames = 0

        def isOpened(self):
            return True

        def set(self, *_):
            return True

        def release(self):
            pass

        def read(self):
            time.sleep(1 / FPS)
            self.frames += 1
            return True, (empty if self.frames < FPS else shown).copy()

    return Camera


def service(photos: dict[str, np.ndarray]):
    """run() as the unit starts it: a reader arrives, a thumb goes up."""
    logged: list[str] = []
    fired, over, written, crashed = threading.Event(), threading.Event(), [], []

    class Loopback:
        def __init__(self, _device, width, height, _fps):
            self.size = width * height * 2

        def write(self, frame):
            written.append(len(frame) == self.size)

        def wait(self, _timeout):
            if over.is_set():
                raise SystemExit
            return 1

    def log(message):
        logged.append(message)
        print(f"     {message}", flush=True)
        if message.startswith("reaction:"):
            fired.set()

    reactions.log = log
    reactions.cv2.VideoCapture = camera(photos["thumb_up"])
    reactions.loopback.find_device = lambda: Path("/dev/null")
    reactions.loopback.Loopback = Loopback
    reactions.cameras = lambda: ["stand-in"]

    # an exception in the recogniser's own thread would otherwise leave the
    # video running and only the reactions dead
    def died(args):
        if args.exc_type is SystemExit:
            return
        crashed.append(repr(args.exc_value))
        sys.__excepthook__(args.exc_type, args.exc_value, args.exc_traceback)
        fired.set()

    threading.excepthook = died
    threading.Thread(target=reactions.run, daemon=True).start()
    fired.wait(TIMEOUT)
    over.set()
    check("the service runs", not crashed, ", ".join(crashed))
    check("a held thumb sets off a thumbs-up", "reaction: thumbs-up" in logged)
    check("video comes out", len(written) > FPS and all(written), f"{len(written)} frames")


def preview(photos: dict[str, np.ndarray]):
    """--try: a window opens, reacts, and ends when it is closed."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["WAYLAND_DISPLAY"] = "stand-in"
    logged: list[str] = []
    shown: list[np.ndarray] = []
    give_up = time.monotonic() + TIMEOUT
    show, key = cv2.imshow, cv2.waitKey

    def imshow(window, frame):
        shown.append(frame)
        show(window, frame)

    def wait_key(delay):
        key(delay)
        if any(m.startswith("reaction:") for m in logged) or time.monotonic() > give_up:
            # closed by the window manager, not Esc: the harder of the two
            cv2.destroyWindow(reactions.PREVIEW)
        return -1

    reactions.log = logged.append
    reactions.cv2.VideoCapture = camera(photos["victory"])
    reactions.cameras = lambda: ["stand-in"]
    cv2.imshow, cv2.waitKey = imshow, wait_key
    try:
        status = reactions.preview()
    finally:
        cv2.imshow, cv2.waitKey = show, key
    check("the preview closes cleanly", status == 0, ", ".join(logged))
    check("the preview reacts to a peace sign", "reaction: balloons" in logged)
    check("the preview shows the picture", len(shown) > FPS, f"{len(shown)} frames")


def main() -> int:
    folder = Path(sys.argv[1])
    photos = {name: cv2.imread(str(folder / f"{name}.jpg"))
              for name in ("thumb_up", "victory", "fist")}
    if any(photo is None for photo in photos.values()):
        print(f"no sample photos in {folder}", file=sys.stderr)
        return 2
    print(f"OpenCV {cv2.__version__}")
    # the service first: it is the one users notice, and it shows a crash
    # as they would meet it
    for part in (lambda: service(photos), lambda: preview(photos),
                 lambda: recognition(photos), drawing):
        try:
            part()
        # one break must not hide the next
        except Exception as error:
            check("no exception", False, repr(error))
    print(f"{len(failures)} failed" if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
