"""Read right-aligned chest stack labels on the Thai market's seller tab."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


# The market clips the fifth inventory row at the bottom of the screen.
COLUMNS = 5
FULL_ROWS = 4
PITCH = 81
SLOTS = COLUMNS * FULL_ROWS


def slot_center(index: int) -> tuple[int, int]:
    """Native tap location of a fully visible slot, in row-major order."""
    if type(index) is not int or not 0 <= index < SLOTS:
        raise ValueError("Invalid inventory slot")
    row, column = divmod(index, COLUMNS)
    return 587 + column * PITCH, 135 + row * PITCH


@lru_cache(maxsize=1)
def _chest():
    with Image.open(Path(__file__).with_name("seller-data") / "empty.png") as image:
        return np.asarray(image.convert("RGB").crop((570, 117, 605, 147)), dtype=np.float32)


# In the inventory font the strokes are top, upper left/right, middle,
# lower left/right and bottom. 1 has a centred stem instead of side bars.
_STROKES = ((5, 0), (7, -3), (7, 3), (10, 0), (13, -3), (13, 3), (15, 0))
_DIGITS = {
    "1110111": 0, "1011101": 2, "1011011": 3, "0111010": 4,
    "1101011": 5, "1101111": 6, "1010010": 7, "1111111": 8, "1111011": 9,
}


def _digit(label, x):
    # Each stroke is two or three pixels wide after downsampling. Use
    # neutral highlights only, so gold chest details cannot be strokes.
    def peak(y, dx):
        return label[y:y+2, x+dx-1:x+dx+2].max()

    strokes = [peak(y, dx) for y, dx in _STROKES]
    if label[4:18, x-4:x+5].min() > 144:
        return None  # a uniformly bright obstruction must not become 8
    if (min(peak(7, 0), peak(13, 0), strokes[0], strokes[3], strokes[6]) >= 200
            and max(strokes[1], strokes[2], strokes[4], strokes[5]) < 199):
        return 1
    # On the middle zero of "100" the antialiased right edge can leak
    # into this area. An 8 has a continuous bar across the centre.
    strokes[3] = label[10:12, x-1:x+2].mean(axis=1).max()
    # Leave a gap between bright strokes and the grey slot background.
    if any(189 < strength < 199 for strength in strokes):
        return None
    return _DIGITS.get("".join("1" if level >= 199 else "0" for level in strokes))


def _clear(label, x):
    # A missing leading digit must leave the normal textured grey floor.
    # At this height the chest does not cross into the next digit cell.
    patch = label[10:17, x-3:x+4]
    return patch.min() >= 145 and patch.max() <= 192 and 162 <= patch.mean() <= 182 and patch.std() >= 2


def quantity(image: Image.Image, index: int) -> int | None:
    """Identify 1–999 chests or return None for an unreadable or non-chest slot."""
    if type(index) is not int or not 0 <= index < SLOTS or not isinstance(image, Image.Image):
        return None
    if image.size not in ((960, 540), (1920, 1080)):
        return None
    scale = image.width // 960
    x, y = slot_center(index)
    area = image.crop(tuple(v * scale for v in (x-17, y-18, x+35, y+34)))
    if "A" in area.getbands() and area.getchannel("A").getextrema()[0] != 255:
        return None
    area = area.convert("RGB")
    if scale == 2:
        area = area.resize((52, 52), Image.Resampling.BILINEAR)
    pixels = np.asarray(area)
    if np.abs(pixels[:30, :35] - _chest()).mean() > 25:
        return None
    label = pixels[32:].min(axis=2)
    # Rightmost centre is at native x=614. The leftmost position is a
    # guard against taking just the last three digits of a longer count.
    value = 0
    centres = (44, 34, 24, 14)
    for place, x in enumerate(centres):
        if _clear(label, x):
            if not all(_clear(label, left) for left in centres[place+1:]):
                return None  # gap in count or a fourth digit
            if place:
                # Leading zeroes and a solitary printed 1 aren't legal labels.
                return value if value > 1 and value >= 10**(place-1) else None
            # A single chest has no badge. Require the intact texture over
            # the entire badge rather than treating a missing read as one.
            blank = label[3:18, 40:49]
            if (blank.min() >= 145 and blank.max() <= 192
                    and blank[5:10, 5:8].mean() - blank[-2:].mean() >= 12):
                return 1
            return None
        if place == 3:
            return None
        digit = _digit(label, x)
        if digit is None:
            return None
        value += digit * 10**place
    return None
