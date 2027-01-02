"""Quantity recognition for 960x540 market dialogs and posted rows."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

# Single-digit quantity center and spacing in each view.
_QUANTITY = {
    "purchase": (759.8, 151, 7.7),
    "confirm": (612.6, 199, 7.7),
    "preview": (612.6, 199, 7.7),
    # The left-aligned count uses the dialog font, not the larger total font.
    "listed": (133.5, 193, 7.7),
}
_ROOT = Path(__file__).parent


def _crop(im, rect):
    x, y, r, b = rect
    if im.width == 960:
        return im.crop(rect).convert("RGB")
    return im.crop((2*x,2*y,2*r,2*b)).convert("RGB").resize(
        (r-x,b-y), Image.Resampling.BILINEAR)


def reference_crop(im, rect):
    """Match the installed seller samples without sampling adjacent fields."""
    patch = _crop(im, rect)
    if im.width == 960:
        patch = patch.resize((patch.width*2,patch.height*2),Image.Resampling.BILINEAR).resize(
            patch.size,Image.Resampling.BILINEAR)
    return np.asarray(patch,dtype=np.float32)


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


def editor_quantity(im, qty):
    """Check the right-aligned count in the gray MAX field before a retry."""
    if type(qty) is not int or not 1<=qty<=999:
        return False
    text=str(qty)
    rgb=np.asarray(_crop(im,(807,137,850,157)),dtype=np.float32)
    ink=235-rgb.mean(2)
    pitch=7.7
    x=843.5-807-pitch*(len(text)-1)
    return bool(np.ptp(rgb,axis=2).max()<30
                and np.abs(ink[:,:round(x-pitch/2-1)]).max()<20
                and _digits(ink,x,9.5,pitch,text))


def _quantity(im, stage, text, row):
    x, y, pitch = _QUANTITY[stage]
    y += 77*row
    if stage == "listed":
        # The quantity is left aligned after the Thai label.
        left, right = 127, 160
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


def matches(image,stage,qty,row=0):
    """Verify the expected count independently of the displayed total."""
    if (not isinstance(image,Image.Image) or image.size not in ((960,540),(1920,1080))
            or type(stage) is not str or stage not in _QUANTITY
            or type(qty) is not int or not 1<=qty<=999
            or type(row) is not int or not 0<=row<=(2 if stage=="listed" else 0)):
        return False
    try:
        return bool(_quantity(image,stage,str(qty),row))
    except (OSError,ValueError,IndexError):
        return False
