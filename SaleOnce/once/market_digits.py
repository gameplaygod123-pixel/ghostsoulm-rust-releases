"""Numeric fields of 960x540 market items. Never inspect wallet balances.

The current unit price is 1,000, so the digits before the thousands comma
must be the entire requested quantity. The fixed comma and three zeroes
are checked independently. All coordinates are native pixel edges.
"""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

# (first quantity digit center x, y), (first total digit center x, y),
# digit spacing, and the reference crop of the amount field.
# Centers here are for single-digit quantities.
_FIELDS = {
    "listing": (None, (513.5, 167.5), 8.4, (437, 149, 590, 188)),
    "purchase": ((759.8, 151), (732.4, 177), 7.7, (674, 163, 770, 190)),
    "confirm": ((612.6, 199), (585.3, 225), 7.7, (538, 212, 618, 238)),
    "preview": ((612.6, 199), (585.3, 225), 7.7, (538, 212, 618, 238)),
    "listed": ((133.5, 193), (303.6, 176.5), 9.1, (266, 164, 374, 191)),
}
_ROOT = Path(__file__).parent


def _crop(im, rect):
    x, y, r, b = rect
    if im.width == 960:
        return im.crop(rect).convert("RGB")
    return im.crop((2*x,2*y,2*r,2*b)).convert("RGB").resize(
        (r-x,b-y), Image.Resampling.BILINEAR)


def _unit(a):
    a = a - a.mean(-1, keepdims=True)
    return a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-6)


def _sample(a, x, y):
    """Bilinear sampling of tiny, subpixel-positioned numerals."""
    u = x.astype(np.int32)
    v = y.astype(np.int32)
    fx, fy = x-u, y-v
    return ((a[v,u]*(1-fx) + a[v,u+1]*fx)*(1-fy) +
            (a[v+1,u]*(1-fx) + a[v+1,u+1]*fx)*fy)


@lru_cache(maxsize=1)
def _glyphs():
    # Ten grayscale ink masks cut from price and duration columns in
    # archived MuMu listings. The atlas contains no screen or account data.
    with Image.open(_ROOT/"market-data"/"digits.png") as im:
        atlas = np.asarray(im.convert("L"), dtype=np.float32)
    glyphs = atlas.reshape(14, 10, 8).transpose(1, 0, 2)
    return _unit(glyphs.reshape(10, -1))


def _scores(a, x, y, pitch):
    xs = (x - .5 + np.arange(-3.5, 4) * pitch/8
          + np.asarray([-1, -.5, 0, .5, 1])[:,None])
    ys = (y - .5 + np.arange(-6.5, 7) * pitch/8
          + np.asarray([-1, -.5, 0, .5, 1])[:,None])
    samples = _sample(a, xs[:,None,None,:], ys[None,:,:,None])
    return (_unit(samples.reshape(25,-1)) @ _glyphs().T).max(0)


# Suffix windows include the separator and all three terminal zeros.
# Native and historical double-sized images have different antialiasing.
@lru_cache(maxsize=7)
def _reference(stage, row):
    rect = _FIELDS[stage][-1]
    if stage in ("listed", "preview"):
        key = "sell2" if stage == "preview" else ("listed2", "timed2", "timed3")[row]
        with Image.open(_ROOT / "seller-data" / (key+".png")) as im:
            return np.asarray(im.crop(rect).convert("RGB"), dtype=np.float32)
    with Image.open(_ROOT / "buyer-data" / (stage+"-total.png")) as im:
        return np.asarray(im.resize((im.width//2, im.height//2), Image.Resampling.BILINEAR)
                          .convert("RGB"), dtype=np.float32)[4:-4,4:-4]


def _digits(a, start, y, pitch, text):
    for i, ch in enumerate(text):
        x = start + i*pitch
        scores = _scores(a, x, y, pitch)
        k = int(ch)
        other = np.max(np.delete(scores,k))
        if scores[k] < .735 or scores[k] < other + .035:
            return False
        ink = a[round(y)-5:round(y)+5,round(x)-3:round(x)+3]
        if ink.max() < 32 or ink.min() < -15:
            return False
    return True


def _quantity(im, stage, text, row):
    (x, y), _, pitch, _ = _FIELDS[stage]
    y += 77*row
    if stage == "listed":
        # The quantity is left aligned after the Thai label.
        left, right = 127, 160
        pitch = 8.4
    else:
        x -= pitch*(len(text)-1)
        right = 767 if stage == "purchase" else 619
        left = right - 42
    rgb = np.asarray(_crop(im,(left,y-10,right,y+10)),dtype=np.float32)
    a = (198 if stage == "listed" else 254) - rgb.mean(2)
    if np.ptp(rgb,axis=2).max()>52:
        return False
    if stage == "listed":
        blank = a[:,round(x-left+pitch*(len(text)-.5)+1):]
    else:
        blank = a[:,:round(x-left-pitch/2-1)]
    return (np.abs(blank).max(initial=0)<22 and
            _digits(a,x-left,10,pitch,text))


def _suffix(rgb, ref, start, offset):
    # Centered prices move by half a character when an extra digit appears.
    if offset == 0:
        diff = np.abs(rgb[:,start:] - ref[:,start:])
        return bool(diff.max() < 36 and diff.mean((0,2)).max() < 9)
    for dx in {int(np.floor(offset)),int(np.ceil(offset))}:
        suffix = rgb[:,start+dx:]
        expected = ref[:,start:-dx]
        diff = np.abs(suffix-expected)
        if diff.max()<52 and diff.mean((0,2)).max()<11:
            return True
    return False


def _total(im, stage, text, row):
    _, (x, y), pitch, (left, top, right, bottom) = _FIELDS[stage]
    rect = (left,top+77*row,right,bottom+77*row)
    patch = _crop(im,rect)
    if im.width==960:
        # Compare with the same reconstruction as the installed price samples.
        patch = patch.resize((patch.width*2,patch.height*2),Image.Resampling.BILINEAR).resize(
            patch.size,Image.Resampling.BILINEAR)
    rgb = np.asarray(patch,dtype=np.float32)
    ref = _reference(stage,row)
    listed = stage in ("listing","listed")
    extra = pitch*(len(text)-1)
    shift = extra/2 if listed else 0
    begin = x - left - extra + shift
    suffix = {"listed":309, "listing":518, "purchase":737,
              "preview":590, "confirm":590}[stage]-left
    if not _suffix(rgb,ref,suffix,shift):
        return False
    end = int(begin-pitch*.5-1)
    if listed:
        if np.max(np.abs(rgb[:,:end]-ref[:,:end])) > 35:
            return False
        ink = ref[:, -4:].mean((1,2))[:,None] - rgb.mean(2)
    else:
        # A popup is right aligned. Its gold symbol moves with the amount.
        coin = ref[:,:int(x-left-pitch/2-1)]
        if not any(np.max(np.abs(rgb[:,:coin.shape[1]-dx] - coin[:,dx:])) < 48
                   for dx in {int(np.floor(extra)),int(np.ceil(extra))}):
            return False
        ink = 254 - rgb.mean(2)
    return _digits(ink,begin,y-top,pitch,text)


def matches(image,stage,qty,row=0):
    """Require the complete numeric quantity and its 1,000-per-unit total.

    The buyer listing gives the quantity via its total and unit price.
    The caller also verifies title, item and unit price, then requires
    the numeric count on both purchase dialogs.
    """
    if (not isinstance(image,Image.Image) or image.size not in ((960,540),(1920,1080))
            or type(stage) is not str or stage not in _FIELDS
            or type(qty) is not int or not 1<=qty<=999
            or type(row) is not int or not 0<=row<=(2 if stage=="listed" else 0)):
        return False
    text = str(qty)
    try:
        return bool((stage == "listing" or _quantity(image,stage,text,row))
                    and _total(image,stage,text,row))
    except (OSError,ValueError,IndexError):
        return False
