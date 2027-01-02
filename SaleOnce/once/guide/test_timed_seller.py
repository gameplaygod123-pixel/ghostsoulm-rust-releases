"""Portable seller checks using only masked market templates, without a device."""
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageEnhance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seller


def sample(key):
    with Image.open(seller.DATA / f"{key}.png") as src:
        return src.convert("RGB")


def panel(kinds, stock=0):
    """Compose independent rows over an empty seller panel in display order."""
    image = sample("empty")
    stack = image.crop((553, 99, 625, 171))
    image.paste((156, 156, 156), (549, 98, 878, 173))
    for index in range(stock):
        image.paste(stack, (553 + 81 * index, 99))
    for index, kind in enumerate(kinds):
        row = sample(f"listed{kind}")
        if index:
            digits = sample(f"timed{index+1}")
            for rect in ((60, 181, 159, 204), (266, 164, 374, 191)):
                row.paste(digits.crop(rect), rect)
        image.paste(row.crop((19, 145, 516, 204)), (19, 145 + 77 * index))
    if kinds:
        counter = sample("listed2" if len(kinds) == 1 else f"timed{len(kinds)}")
        rect = (133, 502, 180, 526)
        image.paste(counter.crop(rect), rect)
    return image


class TimedSellerChecks(unittest.TestCase):
    def test_rows_and_remaining_stock(self):
        for kinds, remaining in (((), 3), ((2,), 2), ((3,), 1), ((3, 2), 1),
                                 ((4, 3), 0), ((4, 2), 0), ((4, 3, 2), 0)):
            small = panel(kinds, remaining)
            for image in (small, small.resize((1920, 1080), Image.Resampling.BILINEAR)):
                with self.subTest(kinds=kinds, resolution=image.size):
                    self.assertEqual(seller.listings(image), kinds)
                    self.assertEqual(seller.stock(image), remaining)
                    if kinds:
                        with self.assertRaises(ValueError):
                            seller.inventory(image)
                    else:
                        self.assertEqual(seller.inventory(image), remaining)

    def test_each_row_requires_name_and_quantity(self):
        for index in range(3):
            y = 77 * index
            for rect in ((157, 152, 180, 175), (129, 186, 138, 200)):
                with self.subTest(index=index, rect=rect):
                    image = panel((4, 3, 2))
                    x, t, r, b = rect
                    image.paste((210, 210, 210), (x, t+y, r, b+y))
                    self.assertIsNone(seller.listings(image))

    def test_posted_rows_ignore_icon_badge_total_and_cancel(self):
        for kinds in ((4,), (4, 3, 2)):
            image = panel(kinds)
            for index in range(len(kinds)):
                y = 77 * index
                # Hide the icon with its badge, the total and the cancel button.
                image.paste("black", (25, 148+y, 80, 204+y))
                image.paste("black", (250, 148+y, 513, 204+y))
            for frame in (image, image.resize((1920, 1080), Image.Resampling.BILINEAR)):
                with self.subTest(kinds=kinds, resolution=frame.size):
                    self.assertEqual(seller.listings(frame), kinds)
                    expected = dict.fromkeys(kinds, 5)
                    self.assertEqual(seller.listings(frame, expected), kinds)
                    expected[kinds[-1]] = 10
                    self.assertIsNone(seller.listings(frame, expected))
                    if len(kinds) == 1:
                        self.assertTrue(seller.listed(frame, 4, 5))
                        self.assertFalse(seller.listed(frame, 3, 5))
                        self.assertFalse(seller.listed(frame, 4, 10))

    def test_counter_must_agree_with_all_visible_rows(self):
        for actual, shown in (((4, 3, 2), (4, 3)), ((3, 2), (3,)), ((2,), ()), ((), (2,))):
            with self.subTest(actual=actual, shown=shown):
                image = panel(actual)
                rect = (133, 502, 180, 526)
                image.paste(panel(shown).crop(rect), rect)
                self.assertIsNone(seller.listings(image))
                with self.assertRaises(ValueError):
                    seller.stock(image)

    def test_bad_tab_fade_or_extra_row(self):
        original = panel((3, 2))
        for image in (sample("buy"), sample("sell2"), ImageEnhance.Brightness(original).enhance(.7)):
            self.assertIsNone(seller.listings(image))
        original.paste(original.crop((19, 145, 516, 204)), (19, 376))
        self.assertIsNone(seller.listings(original))

    def test_obstructed_stack_does_not_look_available(self):
        image = panel((2,), 2)
        image.paste((190, 190, 190), (310, 105, 650, 145))
        self.assertEqual(seller.listings(image), (2,))
        self.assertEqual(seller.stock(image), 0)
        image = panel((2,), 2)
        image.paste((120, 120, 120), (687, 151, 702, 169))
        with self.assertRaises(ValueError):
            seller.stock(image)


if __name__ == "__main__":
    unittest.main()
