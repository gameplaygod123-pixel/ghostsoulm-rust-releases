"""Independent synthetic market numbers, with no device or market access."""
from pathlib import Path
import sys
import unittest

import numpy as np
from PIL import Image

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(_ROOT))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import market_digits as md
from test_portable import buyer_image, seller_image
from test_timed_seller import panel


def _render(rgb, glyphs, number, x, y, advance, contrast):
    """Place captures of single numerals at the market's display scale."""
    width = round(advance)
    height = round(advance*1.75)
    for i, ch in enumerate(number):
        digit = int(ch)
        mask = glyphs.crop((8*digit,0,8*digit+8,14))
        mask = mask.resize((width,height),Image.Resampling.BILINEAR)
        values = np.array(mask,dtype=np.float32) * contrast
        top, left = round(y-height/2),round(x+i*advance-width/2)
        rgb[top:top+height,left:left+width] -= values[:,:,None]


def simulate(image,stage,qty,row=0):
    """Return a copy with numeric qty and total changed, preserving the icon.

    Input must show a five-stack at that stage. No data outside these numeric
    fields is changed. For listings the number on the icon is handled elsewhere.
    """
    text = str(qty)
    if not 1<=qty<=999:
        raise ValueError(qty)
    x2 = image.width==1920
    native = image.resize((960,540),Image.Resampling.BILINEAR) if x2 else image
    rgb = np.array(native.convert("RGB"),dtype=np.float32)
    regions=[]
    with Image.open(_ROOT/"market-data"/"digits.png") as f:
        glyphs = f.convert("L")
    offset = 77*row
    if stage=="listed":
        # Seller's item text is left aligned. The amount is centered.
        rgb[182+offset:204+offset,128:159] = 198
        _render(rgb,glyphs,text,133.5,193+offset,8.4,.64)
        regions.append((128,182+offset,159,204+offset))
        crop = (266,164+offset,374,191+offset)
        x,y,pitch = 303.5,176.5+offset,9.1
        end = 309
    elif stage=="listing":
        crop = (437,149,590,188)
        x,y,pitch = 513.5,167.5,8.4
        end = 518
    else:
        purchase = stage=="purchase"
        x,y,pitch = (732.5,177,7.7) if purchase else (585.5,225,7.7)
        end = 737 if purchase else 590
        qx,qy = (760,151) if purchase else (612.5,199)
        left,right = (725,767) if purchase else (577,619)
        rgb[qy-9:qy+10,left:right]=254
        _render(rgb,glyphs,text,qx-pitch*(len(text)-1),qy,pitch,.85)
        regions.append((left,qy-9,right,qy+10))
        crop = (674,163,770,190) if purchase else (538,212,618,238)
    l,t,r,b = crop
    if stage in ("listing","listed"):
        move = round(pitch*(len(text)-1)/2)
        rgb[t:b,end+move:r] = rgb[t:b,end:r-move].copy()
        left = round(x-move-pitch/2-1)
        rgb[t:b,left:end+move] = rgb[t:b,r-3:r].mean(1,keepdims=True)
        _render(rgb,glyphs,text,x-move,y,pitch,.95)
    else:
        move = round(pitch*(len(text)-1))
        left = round(x-pitch/2-1)
        rgb[t:b,l:left-move] = rgb[t:b,l+move:left].copy()
        rgb[t:b,left-move:end] = 254
        _render(rgb,glyphs,text,x-move,y,pitch,.85)
    regions.append(crop)
    result=image.copy()
    raster=Image.fromarray(np.clip(np.rint(rgb),0,255).astype(np.uint8))
    for rect in regions:
        part=raster.crop(rect)
        if x2:
            part=part.resize((part.width*2,part.height*2),Image.Resampling.BILINEAR)
            rect=tuple(2*n for n in rect)
        result.paste(part,rect)
    return result


def _images():
    for stage in ("purchase","confirm"):
        yield stage,buyer_image(stage,2),0
    yield "preview",seller_image("sell2"),0
    p = panel((4,3,2))
    for row in range(3):
        yield "listed",p,row


class MarketDigitsTests(unittest.TestCase):
    def test_unmodified_real_five_and_wrong_expected_count(self):
        for stage, image, row in _images():
            with self.subTest(stage=stage, row=row):
                self.assertTrue(md.matches(image,stage,5,row))
                for wrong in (1, 2, 3, 4, 6, 7, 8, 9, 15, 50, 100, 555):
                    self.assertFalse(md.matches(image,stage,wrong,row))

    def test_numeric_fields_on_small_and_archive_sizes(self):
        for stage, source, row in _images():
            for size in ((960,540),(1920,1080)):
                base=source.resize(size,Image.Resampling.BILINEAR)
                for qty in (1,2,3,4,6,7,8,9,10,50,100,245,999):
                    with self.subTest(stage=stage,row=row,size=size,qty=qty):
                        im=simulate(base,stage,qty,row)
                        self.assertTrue(md.matches(im,stage,qty,row))
                        self.assertFalse(md.matches(im,stage,5,row))
                        self.assertFalse(md.matches(im,stage,qty%9+1,row))

    def test_only_sellers_require_total_to_match_count(self):
        # Make a 4 next to a total of 5,000. Buyer still reads exactly four.
        for stage,image,row in _images():
            with self.subTest(stage=stage,row=row):
                p=image.resize((960,540),Image.Resampling.BOX)
                four=simulate(p,stage,4,row)
                y=77*row
                rect={"purchase":(725,142,767,161),"preview":(577,190,619,209),
                      "confirm":(577,190,619,209),"listed":(128,182+y,159,204+y)}[stage]
                p.paste(four.crop(rect),rect)
                self.assertEqual(md.matches(p,stage,4,row),stage in ("purchase","confirm"))
                self.assertFalse(md.matches(p,stage,5,row))

    def test_only_sellers_require_total_suffix(self):
        for stage,image,row in _images():
            p=image.resize((960,540),Image.Resampling.BOX)
            y=77*row
            x,t={"purchase":(756,171),
                 "preview":(609,219),"confirm":(609,219),"listed":(332,170+y)}[stage]
            for qty in (4,12,100):
                with self.subTest(stage=stage,row=row,qty=qty):
                    im=simulate(p,stage,qty,row)
                    self.assertTrue(md.matches(im,stage,qty,row))
                    im.paste((231,231,231),(x,t,x+8,t+13))
                    self.assertEqual(md.matches(im,stage,qty,row),stage in ("purchase","confirm"))

    def test_invalid_input_and_row(self):
        p=panel((2,))
        for qty in (-5, 0, True, 4.0, "5", 1000, None):
            self.assertFalse(md.matches(p,"listed",qty))
        for row in (-1, 1, 2, 3, False, "0", 0.5):
            self.assertFalse(md.matches(p,"listed",5,row))
        for stage in ("search","buy","",False,None,[]):
            self.assertFalse(md.matches(p,stage,5))
        for img in (None,Image.new("RGB",(480,270)),Image.new("RGB",(960,540))):
            self.assertFalse(md.matches(img,"listed",5))


if __name__=="__main__":
    unittest.main()
