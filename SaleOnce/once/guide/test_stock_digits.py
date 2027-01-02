"""Offline count recognition. No live devices or unmasked screen data."""
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageDraw, ImageEnhance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seller
from stock_digits import quantity


def screen():
    path = Path(__file__).resolve().parents[1] / "seller-data/empty.png"
    with Image.open(path) as image:
        return image.convert("RGB")


def badge(image, column, text):
    """Synthetic block font and exposed grey floor for testing boundary cases."""
    draw = ImageDraw.Draw(image)
    slot_row, column = divmod(column, 5)
    dy = slot_row * 81
    end = 614 + column * 81
    strip = (174, 176, 179, 182, 183, 185, 186, 185, 182, 175, 167, 159, 155, 155, 160)
    for y, grey in enumerate(strip, 152):
        draw.line((end-6, y+dy, end+5, y+dy), fill=(grey,)*3)
    for pos, char in enumerate(text[::-1]):
        x = end-10*pos
        draw.rectangle((x-4, 152+dy, x+4, 166+dy), fill=(80,)*3)
        # Each row is three blocks. A centred stem distinguishes 1 from 7.
        rows = {
            "0": ("###", "#.#", "#.#", "#.#", "###"),
            "1": ("##.", ".#.", ".#.", ".#.", "###"),
            "2": ("###", "..#", "###", "#..", "###"),
            "3": ("###", "..#", "###", "..#", "###"),
            "4": ("#.#", "#.#", "###", "..#", "..#"),
            "5": ("###", "#..", "###", "..#", "###"),
            "6": ("###", "#..", "###", "#.#", "###"),
            "7": ("###", "..#", "..#", "..#", "..#"),
            "8": ("###", "#.#", "###", "#.#", "###"),
            "9": ("###", "#.#", "###", "..#", "###"),
        }[char]
        for row, (top, bottom) in zip(rows, ((153,155), (156,157), (158,160), (161,163), (164,165))):
            for bit, dx in zip(row, (-3, 0, 3)):
                if bit == "#":
                    draw.rectangle((x+dx-1, top+dy, x+dx+1, bottom+dy), fill=(245,)*3)


def grid(sizes):
    """Draw the native five-column grid independently of the detector."""
    image = screen()
    slot = image.crop((553, 99, 625, 171))
    image.paste((156,)*3, (549, 98, 950, 488))
    for index, count in enumerate(sizes):
        row, col = divmod(index, 5)
        image.paste(slot, (553 + 81*col, 99 + 81*row))
        badge(image, index, "" if count == 1 else str(count))
    return image


class StockDigits(unittest.TestCase):
    def test_existing_fives_and_native_layout(self):
        image = screen()
        for frame in (image, image.resize((1920, 1080), Image.Resampling.BILINEAR)):
            self.assertEqual([quantity(frame, c) for c in range(3)], [5, 5, 5])

    def test_single_chest_and_numeric_labels(self):
        for count in (*range(1, 11), 12, 18, 21, 37, 48, 90, 99, 100, 108, 123):
            with self.subTest(count=count):
                image = screen()
                badge(image, 0, "" if count == 1 else str(count))
                self.assertEqual(quantity(image, 0), count)
                self.assertEqual(quantity(image.resize((1920, 1080), Image.Resampling.BILINEAR), 0), count)

    def test_columns_are_independent(self):
        image = screen()
        for col, text in enumerate(("4", "12", "100")):
            badge(image, col, text)
        self.assertEqual([quantity(image, col) for col in range(3)], [4, 12, 100])

    def test_mixed_stacks_wrap_to_new_rows(self):
        for sizes in ((50,30,50,30,50,30), (50,49,50,49,50,50,3), tuple(range(1,21))):
            image = grid(sizes)
            for frame in (image, image.resize((1920,1080), Image.Resampling.BILINEAR)):
                with self.subTest(sizes=sizes, size=frame.size):
                    self.assertEqual(seller.inventory_sizes(frame), sizes)
                    self.assertEqual(seller.inventory(frame), len(sizes))

    def test_slot_centers_and_clipped_fifth_row(self):
        for index, point in ((0,(587,135)), (4,(911,135)), (5,(587,216)), (19,(911,378))):
            self.assertEqual(seller.slot_center(index), point)
        for invalid in (-1, 20, True, 3.5):
            with self.assertRaises(ValueError):
                seller.slot_center(invalid)
        with self.assertRaisesRegex(ValueError, "20"):
            seller.stack_sizes(grid((50,)*21))

    def test_gap_or_unreadable_badge_beyond_first_row(self):
        image = grid((50,)*8)
        image.paste("black", (687,232,702,250))
        with self.assertRaisesRegex(ValueError, "7"):
            seller.stack_sizes(image)
        image.paste("grey", (553,180,625,252))
        self.assertEqual(seller.stack_sizes(image), (50,)*5)

    def test_unreadable_must_not_become_a_single_chest(self):
        for fill in (0, 120, 174, 255):
            image = screen()
            image.paste((fill,)*3, (606, 151, 621, 169))
            self.assertIsNone(quantity(image, 0))
        image = screen()
        image.paste((200,)*3, (570, 117, 605, 147))
        self.assertIsNone(quantity(image, 0))
        self.assertIsNone(quantity(ImageEnhance.Brightness(screen()).enhance(.8), 0))

    def test_reject_bad_labels_and_unsupported_inputs(self):
        for invalid in ("0", "1", "03", "1000"):
            image = screen()
            badge(image, 0, invalid)
            self.assertIsNone(quantity(image, 0))
        image = screen()
        for invalid in (-1, 20, None, 1.0, True):
            self.assertIsNone(quantity(image, invalid))
        self.assertIsNone(quantity(image.resize((480, 270)), 0))
        self.assertIsNone(quantity(None, 0))


if __name__ == "__main__":
    unittest.main()
