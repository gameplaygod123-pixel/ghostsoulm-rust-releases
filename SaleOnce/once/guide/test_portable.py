"""Offline smoke checks. No device, emulator, session, or capture archive needed."""
from pathlib import Path
import sys
import unittest

import numpy as np
from PIL import Image

# In the distributed tree the guide lives immediately below once/.
# During development PYTHONPATH can point at the corresponding source tree.
_source = Path(__file__).resolve().parents[1]
if (_source / "buyer.py").is_file():
    sys.path.insert(0, str(_source))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import balance
import buyer
import seller
from test_timed_seller import panel


ONCE = Path(buyer.__file__).resolve().parent
KINDS = (2, 3, 4)
# Top-left positions on a 960x540 screen. Keep these independent of the
# detector so a misplaced field fails the test even if the crop size matches.
POSITIONS = {
    "search": dict(tab=(56, 60), head=(308, 95), icon=(244, 141), name=(295, 142)),
    "listing": dict(sort=(434, 94), icon=(175, 141), name=(227, 143),
                    qty=(210, 173), total=(437, 149), unit=(604, 149)),
    "purchase": dict(head=(494, 102), icon=(201, 110), name=(278, 104),
                     qty=(675, 137), total=(674, 163), unit=(674, 190), btn=(639, 447)),
    "confirm": dict(head=(345, 62), icon=(352, 108), name=(420, 104),
                    qty=(538, 187), total=(538, 212), unit=(538, 238),
                    question=(396, 307), btn=(488, 433)),
}


def buyer_image(stage, kind):
    image = Image.new("RGB", (1920, 1080))
    for field, (x, y) in POSITIONS[stage].items():
        label = f"name-{kind}" if field == "name" else field
        with Image.open(ONCE / "buyer-data" / f"{stage}-{label}.png") as patch:
            # References include four native pixels of interpolation padding.
            image.paste(patch, (2*x - 8, 2*y - 8))
    return image


def seller_image(name):
    with Image.open(ONCE / "seller-data" / f"{name}.png") as sample:
        return sample.convert("RGB")


def gold_image(value):
    # Construct a five-digit market balance using only the shipped glyphs.
    with np.load(ONCE / "balance-data" / "digits.npz", allow_pickle=False) as refs:
        data = np.zeros((1080, 1920, 3), dtype=np.uint8)
        data[:90] = (60, 77, 102)
        data[125:171, 90:1000] = 254
        data[22:90, 127:402] = refs["title"][:, :, None]
        data[40:82, 1565:1609] = refs["coin"]
        data[81:85, 1623:1710] = 230
        data[72:80, 1655:1661] = 195
        for ch, x in zip(str(value), (1628, 1645, 1671, 1688, 1705), strict=True):
            glyph = refs["digits"][refs["labels"] == int(ch)][0]
            data[49:78, x-8:x+8] = glyph[:, :, None]
    return Image.fromarray(data)


class PortableChecks(unittest.TestCase):
    def test_buyer_requires_correct_stage_and_kind(self):
        for stage in POSITIONS:
            for kind in KINDS:
                full = buyer_image(stage, kind)
                for image in (full, full.resize((960, 540), Image.Resampling.BOX)):
                    with self.subTest(stage=stage, kind=kind, size=image.size):
                        found = [k for k in KINDS if buyer.matches(image, stage, k, 5)]
                        self.assertEqual(found, [kind])
                        for other in POSITIONS:
                            if other != stage:
                                self.assertFalse(buyer.matches(image, other, kind, 5))

    def test_buyer_rejects_missing_evidence(self):
        for stage, spots in (
            ("search", [(343, 169)]),
            ("listing", [(576, 110), (195, 154), (709, 168)]),
            ("purchase", [(760, 151), (759, 203), (697, 465)]),
            ("confirm", [(613, 199), (613, 251), (545, 450)]),
        ):
            for x, y in spots:
                with self.subTest(stage=stage, spot=(x, y)):
                    image = buyer_image(stage, 2).resize((960, 540), Image.Resampling.BOX)
                    image.paste((130, 130, 130), (x-4, y-5, x+4, y+5))
                    self.assertFalse(buyer.matches(image, stage, 2, 5))

    def test_inventory_rejects_unreadable_quantity(self):
        self.assertEqual((seller.PRICE, seller.PRICE * 5), (1000, 5000))
        image = seller_image("empty")
        self.assertEqual(seller.inventory(image), 3)
        self.assertEqual(seller.inventory_sizes(image), (5, 5, 5))
        image.paste((120, 120, 120), (606, 151, 621, 169))
        with self.assertRaises(ValueError):
            seller.inventory(image)

    def test_preview_and_listing_distinguish_armor_and_weapons(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                preview = seller_image(f"sell{kind}")
                self.assertEqual(seller.preview(preview, 5), kind)
                preview.paste((120, 120, 120), (538, 212, 618, 238))
                self.assertEqual(seller.preview(preview), kind)
                listed = panel((kind,))
                self.assertFalse(seller.empty(listed))
                self.assertEqual([k for k in KINDS if seller.listed(listed, k, 5)], [kind])

    def test_balance_and_obstructed_first_digit(self):
        for amount in (50_000, 45_000, 30_003):
            full = gold_image(amount)
            for image in (full, full.resize((960, 540), Image.Resampling.BOX)):
                with self.subTest(amount=amount, size=image.size):
                    self.assertEqual(balance.read_gold(image), amount)
            full.paste((60, 77, 102), (1620, 49, 1636, 78))
            self.assertIsNone(balance.read_gold(full))


if __name__ == "__main__":
    unittest.main()
