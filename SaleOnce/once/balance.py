"""Read the underlined gold balance in the open market header, without OCR."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def _templates():
    with np.load(Path(__file__).with_name("balance-data") / "digits.npz", allow_pickle=False) as z:
        return (z["labels"], z["digits"].astype(np.float32),
                z["coin"].astype(np.float32), z["title"].astype(np.float32))


def _centers(n):
    # The field is right aligned. Each thousands separator takes half a cell.
    return [round(1705 - 17.15 * i - 8.35 * (i // 3)) for i in reversed(range(n))]


def _mse(patch, template):
    return np.mean(np.square(patch - template))


def read_gold(image: Image.Image) -> int | None:
    """Return None for unsupported, obscured, or ambiguous market headers."""
    if image.size == (960, 540):
        top = image.crop((0, 0, 960, 90)).resize((1920, 180), Image.Resampling.BILINEAR)
    elif image.size == (1920, 1080):
        top = image.crop((0, 0, 1920, 180))
    else:
        return None
    if "A" in top.getbands() and top.getchannel("A").getextrema()[0] < 255:
        return None

    # The first buy dialog dims the tabs but leaves all balances visible.
    gray = np.asarray(top.convert("L"), dtype=np.float32)
    if gray[125:171, 90:1000].mean() < 240:
        return None
    labels, glyphs, coin, title = _templates()
    if _mse(gray[22:90, 127:402], title) > 18**2:
        return None

    # Determine digit count from the coin, never by dropping a weak prefix.
    rgb = np.asarray(top.convert("RGB"), dtype=np.float32)
    lengths = []
    for n in range(1, 10):
        left = round(1714 - 17.15 * n - 8.35 * ((n - 1) // 3))
        if any(_mse(rgb[40:82, x-22:x+22], coin) < 18**2
               for x in range(left - 35, left - 30)):
            lengths.append((n, left))
    if len(lengths) != 1:
        return None
    n, left = lengths[0]
    if gray[81:85, left+3:1710].mean(axis=0).min() < 130:
        return None
    for group in range((n - 1) // 3):
        x = 1658 - 60 * group
        if gray[72:80, x-3:x+3].mean() < 138:
            return None

    cells = np.stack([gray[49:78, x-8:x+8] for x in _centers(n)])
    errors = np.mean(np.square(cells[:, None] - glyphs), axis=(2, 3))
    # Compare distinct digits, not two examples of the same glyph.
    scores = np.sqrt(np.stack([errors[:, labels == d].min(axis=1) for d in range(10)]))
    digits = scores.argmin(axis=0)
    best, runner_up = np.sort(scores, axis=0)[:2]
    if (best > 15).any() or (runner_up - best < 7).any():
        return None
    if n > 1 and digits[0] == 0:
        return None
    return int("".join(str(d) for d in digits))
