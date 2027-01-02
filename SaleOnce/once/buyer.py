"""Offline, fixed-layout buyer checks. No input or transport operations."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
import market_digits
from seller import REFERENCE_QTY


_DATA = Path(__file__).resolve().with_name("buyer-data")
# Coordinates on the native MuMu surface. Only the first result is eligible.
# Search does not require existing stock. The caller checks its action button.
# The only price field used by the buyer is the per-item price.
_BOXES = {
    "search": {
        "tab": (56, 60, 146, 92),
        "head": (308, 95, 699, 127),
        "icon": (244, 141, 294, 193),
        "name": (295, 142, 547, 191),
    },
    "listing": {
        "sort": (434, 94, 590, 128),
        "icon": (175, 141, 226, 193),
        "name": (227, 143, 427, 192),
        "unit": (604, 149, 754, 188),
    },
    "purchase": {
        "head": (494, 102, 766, 128),
        "icon": (201, 110, 275, 183),
        "name": (278, 104, 478, 185),
        "unit": (674, 190, 770, 219),
        "btn": (639, 447, 757, 484),
    },
    "confirm": {
        "head": (345, 62, 614, 90),
        "icon": (352, 108, 414, 170),
        "name": (420, 104, 613, 171),
        "unit": (538, 238, 618, 265),
        "question": (396, 307, 560, 341),
        "btn": (488, 433, 604, 467),
    },
}
_NATIVE = (960, 540)
_FULL = (1920, 1080)
_PAD = 4


@lru_cache(maxsize=40)
def _samples(stage, field, kind):
    label = f"name-{kind}" if field == "name" else field
    x, y, right, bottom = _BOXES[stage][field]
    size = right - x + 2 * _PAD, bottom - y + 2 * _PAD
    with Image.open(_DATA / f"{stage}-{label}.png") as ref:
        if ref.mode != "RGB" or ref.size != tuple(2 * n for n in size):
            raise ValueError("invalid buyer reference")
        # The border keeps the interpolation kernel off the crop edge.
        full = np.asarray(ref, dtype=np.int16)[8:-8, 8:-8]
        reduced = tuple(
            np.asarray(ref.resize(size, mode), dtype=np.int16)[4:-4, 4:-4]
            for mode in Image.Resampling
        )
    return full, reduced


# Native MuMu sprites can be sharper than the archived 2x samples. The
# visible part of the icon differs by stage, including the stack badge.
# Only these fields have an alternative. Text, prices and counts still
# have to pass their own checks in the same frame.
_NATIVE_PATCHES = {
    ("search", "icon"): "search-icon",
    ("listing", "icon"): "listing-icon",
    ("purchase", "icon"): "purchase-icon",
    ("confirm", "icon"): "confirm-icon",
    ("confirm", "btn"): "confirm-btn",
    ("listing", "sort"): "listing-sort-unit",
}


@lru_cache(maxsize=len(_NATIVE_PATCHES))
def _native_patch(label, size):
    try:
        with Image.open(_DATA / f"{label}-540.png") as ref:
            if ref.mode == "RGB" and ref.size == size:
                return np.asarray(ref, dtype=np.int16)
    except (OSError, ValueError):
        pass
    # An unavailable extra sample must not disable the original checks.
    return None


def _same(a, b):
    # Rounding in the renderer differs by a few intensity levels. Never
    # average over the whole price, since one changed stroke can turn 0 into 3.
    return np.max(np.abs(a - b)) <= 5


def matches(image: Image.Image, stage: str, kind: int, qty=REFERENCE_QTY) -> bool:
    """Verify the selected stack at 1,000 gold per item.

    Search verifies the item. The caller checks receipt of the purchase.
    """
    return mismatch(image, stage, kind, qty) == ""


def mismatch(image: Image.Image, stage: str, kind: int, qty=REFERENCE_QTY) -> str:
    """Return the first failed field, or an empty string for a complete match."""
    if not isinstance(image, Image.Image) or image.size not in (_NATIVE, _FULL):
        return "image"
    if type(kind) is not int or kind not in (2, 3, 4):
        return "kind"
    if not isinstance(stage, str) or stage not in _BOXES:
        return "stage"
    if type(qty) is not int or qty<1:
        return "qty"
    native = image.size == _NATIVE
    # A native capture or a downsampled archival capture must use a single
    # consistent reconstruction for all fields of the same screenshot.
    modes = set(range(len(Image.Resampling))) if native else set()
    direct = True
    try:
        for field, (x, y, right, bottom) in _BOXES[stage].items():
            full, reduced = _samples(stage, field, kind if field == "name" else 0)
            strip = 0
            if stage == "search" and field == "tab":
                # The sidebar can show through the bottom two rows of the Buy
                # tab. Keep the label and the active underline in the comparison.
                strip = 2
            elif field == "icon" and stage in ("listing", "purchase"):
                # A 4 extends above the 5 used in the reference image.
                # Read quantity from the text on the two dialogs instead.
                strip = 24 if stage == "purchase" else 20
            if strip:
                bottom -= strip
                full = full[:-2 * strip]
                reduced = tuple(t[:-strip] for t in reduced)
            if field=="unit" and stage in ("purchase","confirm"):
                # Keep the resize filter clear of the adjacent total field.
                y+=2
                full=full[4:]
                reduced=tuple(t[2:] for t in reduced)
            if not native:
                region = image.crop((2*x, 2*y, 2*right, 2*bottom)).convert("RGB")
                if not _same(np.asarray(region, dtype=np.int16), full):
                    return field
                continue
            label = _NATIVE_PATCHES.get((stage, field))
            if label:
                # The alternate sort highlights the unit-price header. Require
                # BOTH columns in that state, not just a gray total-price tab.
                end = 757 if field == "sort" else right
                ref = _native_patch(label, (end - x, bottom - y))
                patch = image.crop((x, y, end, bottom)).convert("RGB")
                if ref is not None and _same(np.asarray(patch, dtype=np.int16), ref):
                    continue
            region = image.crop((x-_PAD, y-_PAD, right+_PAD, bottom+_PAD)).convert("RGB")
            if direct:
                # MuMu archives enlarge the device's original RGB by 2x.
                large = region.resize((region.width*2, region.height*2), Image.Resampling.BILINEAR)
                direct = _same(np.asarray(large, dtype=np.int16)[8:-8, 8:-8], full)
            if modes:
                sample = np.asarray(region, dtype=np.int16)[4:-4, 4:-4]
                modes = {m for m in modes if _same(sample, reduced[m])}
            if not direct and not modes:
                return field
        if stage in ("purchase","confirm") and not market_digits.matches(image,stage,qty):
            return "qty"
    except (OSError, ValueError):
        return field
    return ""
