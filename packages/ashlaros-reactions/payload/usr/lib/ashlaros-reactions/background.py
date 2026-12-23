"""The background: who is in the picture, and the room blurred or replaced.

The mask comes from MediaPipe's landscape selfie segmenter, 250 KB, which
OpenCV runs to within 0.00002 of Google's own runtime.

When in doubt this hides. Someone who turned it on is hiding a room, so
until there is a mask, and whenever the masks stop coming, the whole
picture is blurred, or the image shown with nobody in front of it.
"""

import threading
import time
from pathlib import Path

import cv2
import numpy as np

MASK_SIZE = 256, 144
# The blur is worked out at an eighth of the size: it is soft anyway, and at
# a quarter it took half of the time there is for a frame.
SHRINK = 8
# In pixels at that size; 1280 wide, a face behind you is not a face.
SIGMA = 4.5
# A mask older than this is not trusted.
STALE = 0.5
# How sure the model has to be that a pixel is a person: below the first it
# is background, above the second it is not, and between them it fades.
EDGE = 0.35, 0.75


class Background(threading.Thread):
    """Masks the newest frame whenever it is free, off the video's thread.

    apply() returns the frame before the one it is given: by then its own
    mask has usually arrived, where the newest mask on the newest frame
    trails a moving head by a frame and shows a rim of the room."""

    def __init__(self, models: Path, image: np.ndarray | None = None):
        super().__init__(daemon=True)
        # what to put behind the person, at the frame's size; None to blur
        self.image = image
        # by path: see hands.py. One input, one output, so any engine will do
        self.net = cv2.dnn.readNetFromTFLite(str(models / "selfie_segmenter_landscape.tflite"))
        self.lock = threading.Condition()
        self.reset()

    def reset(self):
        """Forgets the picture: another camera is another room."""
        with self.lock:
            self.waiting = self.held = self.mask = None
            self.stamp = 0.0
            # a mask being worked out now belongs to the old picture
            self.session = object()

    def segment(self, frame: np.ndarray) -> np.ndarray:
        self.net.setInput(cv2.dnn.blobFromImage(frame, 1 / 255, MASK_SIZE, swapRB=True))
        mask = self.net.forward().reshape(MASK_SIZE[1], MASK_SIZE[0])
        low, high = EDGE
        return np.clip((mask - low) / (high - low), 0, 1).astype(np.float32)

    def run(self):
        while True:
            with self.lock:
                while self.waiting is None:
                    self.lock.wait()
                frame, self.waiting, session = self.waiting, None, self.session
            mask = self.segment(frame)
            with self.lock:
                if session is self.session:
                    self.mask, self.stamp = mask, time.monotonic()

    def apply(self, frame: np.ndarray) -> np.ndarray:
        with self.lock:
            self.waiting = frame
            self.lock.notify()
            shown, self.held = self.held, frame
            mask = self.mask if time.monotonic() - self.stamp < STALE else None
        shown = frame if shown is None else shown
        if self.image is None:
            return blur(shown, mask)
        return self.image.copy() if mask is None else compose(shown, self.image, mask)


def blur(frame: np.ndarray, mask: np.ndarray | None) -> np.ndarray:
    """A new frame: the person as they were, the rest blurred."""
    height, width = frame.shape[:2]
    small = cv2.resize(frame, (width // SHRINK, height // SHRINK), interpolation=cv2.INTER_AREA)
    if mask is None:
        soft = cv2.GaussianBlur(small, (0, 0), SIGMA)
        return cv2.resize(soft, (width, height), interpolation=cv2.INTER_LINEAR)
    # only the background is blurred into the background: with the person
    # in it, their colours would glow around them
    room = 1 - cv2.resize(mask, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_LINEAR)
    weight = cv2.GaussianBlur(room, (0, 0), SIGMA)[:, :, None] + 1e-3
    soft = cv2.GaussianBlur(small * room[:, :, None], (0, 0), SIGMA) / weight
    soft = np.clip(soft, 0, 255).astype(np.uint8)
    soft = cv2.resize(soft, (width, height), interpolation=cv2.INTER_LINEAR)
    return compose(frame, soft, mask)


def compose(frame: np.ndarray, behind: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """The person in the frame, in front of something else."""
    height, width = frame.shape[:2]
    # in bytes: within one level of blending in floats, at half the time
    person = cv2.resize(np.round(mask * 255).astype(np.uint8), (width, height),
                        interpolation=cv2.INTER_LINEAR)
    person = cv2.merge([person] * 3)
    return cv2.add(cv2.multiply(frame, person, scale=1 / 255),
                   cv2.multiply(behind, 255 - person, scale=1 / 255))
